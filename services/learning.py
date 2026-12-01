import asyncio
import re
from copy import deepcopy
from datetime import datetime, timezone
from secrets import SystemRandom
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import Database
from models import Lesson, Turn
from schemas import (
    Action, Assessment, ChoiceDraft, GuidedDraft, Hint, OpenDraft, Plan, Question, RouteDraft, StartLesson, Step,
)
from services import battle, demo, review
from services.llm import ProviderError, Tutor


class LearningError(RuntimeError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def new_card(question: Question, kind: str, **fields) -> dict:
    return {"id": str(uuid4()), "kind": kind, "question": question.model_dump(), "hints": [], **fields}


def live_choice(draft: ChoiceDraft) -> Question:
    try:
        question = draft.question()
    except ValidationError as error:
        raise ProviderError("Модель предложила одинаковые варианты ответа. Попробуйте ещё раз.") from error
    SystemRandom().shuffle(question.options)
    return question


def hint_reveals_answer(question: dict, hint: str) -> bool:
    if question["kind"] == "choice":
        answer = next(option["text"] for option in question["options"] if option["id"] == question["correct_id"])
    else:
        answer = question["reference"]
    # Это проверка простого совпадения, а не универсальная оценка смысла.
    return bool(1 <= len(answer) <= 48 and re.search(rf"(?<!\w){re.escape(answer)}(?!\w)", hint, re.IGNORECASE))


def find_topic(state: dict, topic_id: str | None) -> dict:
    for topic in state["topics"]:
        if topic["id"] == topic_id:
            return topic
    raise LearningError("Тема не найдена.", 404)


def visible_card(card: dict | None) -> dict | None:
    if not card:
        return None
    question = card["question"]
    return {
        "id": card["id"], "kind": card["kind"], "answer_kind": question["kind"],
        "prompt": question["prompt"], "options": question["options"],
        "hints": card["hints"], "topic_id": card.get("topic_id"),
        "theory": card.get("theory") if card.get("mode") == "guided" else None,
    }


def public_lesson(lesson: Lesson) -> dict:
    s = lesson.state
    scheduled = [t for t in s["topics"] if t.get("review")]
    return {
        "id": lesson.id, "revision": lesson.revision, "busy": lesson.active_request is not None,
        "goal": s["goal"], "source": s["source"], "phase": s["phase"], "mode": s["mode"],
        "assessment": s["assessment"], "diagnostic_step": len(s["observations"]) + 1,
        "current": s["current"], "card": visible_card(s["card"]), "feedback": s["feedback"],
        "battle": s.get("battle"),
        "review": {
            "card": visible_card(s.get("review_card")), "feedback": s.get("review_feedback"),
            "due": [t["id"] for t in scheduled if review.available(t["review"])],
            "next_due": min((t["review"]["due"] for t in scheduled), default=None),
        },
        "topics": [
            {"id": t["id"], "title": t["title"], "summary": t["summary"], "requires": t["requires"],
             "status": "mastered" if t["material"] else "active" if t["id"] == s["current"] else "unseen",
             "material": t["material"]["theory"] if t["material"] else None}
            for t in s["topics"]
        ],
    }


class Learning:
    def __init__(self, db: Database, tutor: Tutor):
        self.db = db
        self.tutor = tutor

    def get(self, lesson_id: str) -> dict:
        with Session(self.db.engine) as session:
            lesson = session.get(Lesson, lesson_id)
            if not lesson:
                raise LearningError("Урок не найден.", 404)
            return public_lesson(lesson)

    def list(self) -> list[dict]:
        with Session(self.db.engine) as session:
            lessons = session.scalars(select(Lesson).order_by(Lesson.state["created"].as_float().desc()).limit(30))
            return [{"id": row.id, "goal": row.state["goal"], "source": row.state["source"]}
                    for row in lessons]

    async def start(self, data: StartLesson) -> dict:
        state = {
            "goal": demo.GOAL if data.source == "demo" else data.goal, "source": data.source,
            "phase": "diagnosis", "mode": None, "topics": [], "current": None,
            "assessment": None, "observations": [], "card": None, "feedback": None,
            "retry": 0, "created": datetime.now(timezone.utc).timestamp(),
        }
        state["card"] = new_card(await self.diagnostic(state), "diagnostic")
        with self.db.write() as session:
            lesson = Lesson(id=str(uuid4()), revision=0, state=state)
            session.add(lesson)
            return public_lesson(lesson)

    async def action(self, lesson_id: str, action: Action) -> dict:
        key = str(action.request_id)
        payload = action.model_dump(mode="json", exclude={"request_id"})
        with self.db.write() as session:
            lesson = session.get(Lesson, lesson_id)
            if not lesson:
                raise LearningError("Урок не найден.", 404)
            previous = session.get(Turn, (lesson_id, key))
            if previous:
                if previous.payload != payload:
                    raise LearningError("Этот ID уже принадлежит другому действию.", 409)
                if previous.status == "done":
                    return public_lesson(lesson)
                raise LearningError("Действие уже запущено или было прервано. Обновите урок.", 409)
            if lesson.active_request or lesson.revision != action.revision:
                raise LearningError("Состояние урока изменилось. Обновите урок.", 409)
            lesson.active_request = key
            session.add(Turn(lesson_id=lesson_id, request_id=key, payload=payload, status="running"))
            state = deepcopy(lesson.state)

        try:
            await self.apply(state, action)
            with self.db.write() as session:
                lesson = session.get(Lesson, lesson_id)
                if not lesson or lesson.active_request != key or lesson.revision != action.revision:
                    raise LearningError("Состояние урока изменилось. Обновите урок.", 409)
                lesson.state = state
                lesson.revision += 1
                lesson.active_request = None
                session.get(Turn, (lesson_id, key)).status = "done"
                return public_lesson(lesson)
        except (Exception, asyncio.CancelledError):
            with self.db.write() as session:
                lesson = session.get(Lesson, lesson_id)
                if lesson and lesson.active_request == key:
                    lesson.active_request = None
                turn = session.get(Turn, (lesson_id, key))
                if turn and turn.status == "running":
                    turn.status = "failed"
            raise

    async def diagnostic(self, s: dict) -> Question:
        answers = s["observations"]
        if s["source"] == "demo":
            return Question.model_validate(demo.diagnostic(len(answers), answers))
        draft = await self.tutor.generate(
            "probe", "Задай один конкретный диагностический вопрос по цели. Используй небольшие числа "
            "или простой случай, если уместно. correct_answer — единственный верный ответ; "
            "distractor_one и distractor_two — разные неверные ответы. Не повторяй предыдущий вопрос.",
            ChoiceDraft, {"цель": s["goal"], "предыдущие ответы": answers},
        )
        return live_choice(draft)

    async def make_plan(self, s: dict) -> Plan:
        if s["source"] == "demo":
            return Plan.model_validate(demo.plan(s["observations"]))
        draft = await self.tutor.generate(
            "teacher", "Составь две разные учебные темы по ответам ученика. Первая — одна недостающая "
            "идея, вторая — её применение к цели. Названия должны различаться. Обозначь, нужна ли "
            "первая тема для второй. assessment — краткое наблюдение, не оценка личности.",
            RouteDraft, {"цель": s["goal"], "ответы": s["observations"]},
        )
        try:
            return draft.plan()
        except ValidationError as error:
            raise ProviderError("Модель не предложила две разные темы. Попробуйте ещё раз.") from error

    async def exercise(self, s: dict, topic: dict, practice: bool = False) -> dict:
        if s["source"] == "demo":
            step = Step.model_validate(demo.step(topic["title"], s["retry"] % 2 == 1, practice))
        else:
            context = {"цель": s["goal"], "тема": topic["title"], "фокус": topic["summary"],
                       "изученное": [t["title"] for t in s["topics"] if t["material"]],
                       "материал": topic["material"]["theory"] if topic["material"] else None,
                       "предыдущая обратная связь": s["feedback"]}
            if not practice and s["mode"] == "guided":
                draft = await self.tutor.generate(
                    "teacher", "Напиши в theory короткую идею и один пример. В prompt дай новую "
                    "задачу на ту же идею. correct_answer — единственный верный ответ; "
                    "distractor_one и distractor_two — разные неверные ответы. Объясни ответ.",
                    GuidedDraft, context,
                )
                step = Step(theory=draft.theory, question=live_choice(draft))
            else:
                task = await self.tutor.generate(
                    "practice" if practice else "teacher",
                    "Напиши выполнимую задачу с коротким открытым ответом. Не раскрывай ответ в prompt. "
                    "reference — полный правильный ответ, theory — краткое объяснение после решения.",
                    OpenDraft, context,
                )
                step = Step(theory=task.theory, question=Question(
                    prompt=task.prompt, kind="open", options=[], correct_id=None, reference=task.reference,
                ))
        return new_card(step.question, "practice" if practice else "study", topic_id=topic["id"],
                        mode="discovery" if practice else s["mode"], theory=step.theory)

    async def apply(self, s: dict, a: Action) -> None:
        if a.kind == "answer":
            await self.answer(s, a)
        elif a.kind in {"choose_mode", "next"}:
            if s["phase"] not in {"plan", "learning"} or s["card"]:
                raise LearningError("Сначала завершите текущее задание.")
            if a.kind == "choose_mode":
                if not a.mode:
                    raise LearningError("Выберите режим обучения.")
                s["mode"] = a.mode
            if not s["mode"]:
                raise LearningError("Сначала выберите режим обучения.")
            topic = find_topic(s, s["current"])
            if any(not find_topic(s, prerequisite)["material"] for prerequisite in topic["requires"]):
                raise LearningError("Сначала освойте предпосылки темы.")
            s["card"] = await self.exercise(s, topic)
            s["phase"] = "learning"
            s["feedback"] = None
        elif a.kind == "practice":
            if s["card"]:
                raise LearningError("Сначала завершите текущее задание.")
            topic = find_topic(s, a.topic_id)
            if not topic["material"]:
                raise LearningError("Практика доступна после освоения темы.")
            s["card"] = await self.exercise(s, topic, practice=True)
            s["feedback"] = None
        elif a.kind == "hint":
            await self.add_hint(s, a)
        elif a.kind == "show_theory":
            card = self.target(s, a)
            if card["kind"] != "study" or card.get("mode") != "discovery":
                raise LearningError("Для этого задания объяснение недоступно.")
            card["mode"] = s["mode"] = "guided"
            s["feedback"] = None
        elif a.kind.startswith("battle_"):
            await self.battle_action(s, a)
        elif a.kind.startswith("review_"):
            await self.review_action(s, a)
        else:
            raise LearningError("Это действие ещё недоступно.")

    @staticmethod
    def target(s: dict, a: Action) -> dict:
        if not s["card"] or s["card"]["id"] != a.item_id:
            raise LearningError("Это задание уже изменилось. Обновите урок.", 409)
        return s["card"]

    async def evaluate(self, s: dict, q: dict, a: Action) -> tuple[Assessment, str]:
        if q["kind"] == "choice":
            option = next((o for o in q["options"] if o["id"] == a.option_id), None)
            if not option:
                raise LearningError("Выберите один вариант.")
            correct = a.option_id == q["correct_id"]
            return Assessment(outcome="correct" if correct else "incorrect", feedback=q["reference"]), option["text"]
        if not a.answer:
            raise LearningError("Введите ответ.")
        if s["source"] == "demo":
            return Assessment.model_validate(demo.grade(a.answer, q["reference"])), a.answer
        grade = await self.tutor.generate(
            "teacher", "Проверь открытый ответ по зафиксированному эталону. При существенной ошибке "
            "верни incorrect, если ответ неоднозначен — uncertain. Подскажи, где сбой, без готового решения.",
            Assessment, {"вопрос": q["prompt"], "закрытый эталон": q["reference"], "ответ ученика": a.answer},
        )
        return grade, a.answer

    async def answer(self, s: dict, a: Action) -> None:
        card = self.target(s, a)
        grade, text = await self.evaluate(s, card["question"], a)
        if card["kind"] == "diagnostic":
            s["observations"].append({"question": card["question"]["prompt"], "answer": text,
                                      "outcome": grade.outcome})
            if len(s["observations"]) < 2:
                s["card"] = new_card(await self.diagnostic(s), "diagnostic")
                return
            plan = await self.make_plan(s)
            s["assessment"] = plan.assessment
            s["topics"] = [
                {"id": f"t{i}", "title": topic.title, "summary": topic.summary,
                 "requires": [f"t{ref}" for ref in topic.requires], "material": None}
                for i, topic in enumerate(plan.topics, 1)
            ]
            s["card"], s["phase"], s["current"] = None, "plan", s["topics"][0]["id"]
            return

        topic = find_topic(s, card["topic_id"])
        if grade.outcome == "correct":
            s["feedback"] = {"tone": "success", "title": "Верно", "text": grade.feedback,
                             "theory": card["theory"] if card["mode"] == "discovery" else None}
            s["card"] = None
            if card["kind"] == "study":
                topic["material"] = {"theory": card["theory"], "question": card["question"]}
                topic["review"] = review.schedule()
                s["current"] = next((t["id"] for t in s["topics"] if not t["material"]), None)
                s["phase"] = "learning" if s["current"] else "complete"
                s["retry"] = 0
        elif grade.outcome == "uncertain":
            s["feedback"] = {"tone": "neutral", "title": "Уточните ответ", "text": grade.feedback}
        elif card["mode"] == "discovery":
            card["last_attempt"] = text
            s["feedback"] = {"tone": "neutral", "title": "Ещё одна попытка",
                             "text": "Этот вариант не подходит. Попробуйте другой ход или возьмите подсказку."
                             if card["question"]["kind"] == "choice" else grade.feedback}
        else:
            s["feedback"] = {"tone": "neutral", "title": "Разберём этот шаг", "text": grade.feedback}
            s["card"] = None
            s["retry"] += 1

    async def add_hint(self, s: dict, a: Action) -> None:
        card = self.target(s, a)
        if card.get("mode") != "discovery" or len(card["hints"]) >= 3:
            raise LearningError("Больше подсказок нет. Попробуйте применить предыдущие.")
        level = len(card["hints"]) + 1
        topic = find_topic(s, card["topic_id"])
        if s["source"] == "demo" and not a.use_live:
            text = demo.hint(topic["title"], level)
        else:
            result = await self.tutor.generate(
                "practice", "Дай одну короткую подсказку указанного уровня: назови действие, "
                "которое ученик может сам выполнить. Не вычисляй итог и не называй ответ.",
                Hint, {"задача": card["question"]["prompt"], "тема": topic["summary"],
                       "уровень": level, "ход мысли ученика": a.answer or card.get("last_attempt"),
                       "предыдущие подсказки": card["hints"]},
            )
            if hint_reveals_answer(card["question"], result.text):
                raise ProviderError("Модель раскрыла ответ вместо подсказки. Запросите другую подсказку.")
            text = ("ИИ: " if s["source"] == "demo" else "") + result.text
        card["hints"].append(text)

    async def battle_action(self, s: dict, a: Action) -> None:
        active = s.get("battle")
        if a.kind == "battle_start":
            if active and active["open"]:
                raise LearningError("Сначала завершите текущую дискуссию.")
            topic = find_topic(s, a.topic_id)
            if not topic["material"]:
                raise LearningError("Дискуссия открывается после освоения темы.")
            source = "live" if a.use_live else s["source"]
            if source == "live" and not self.tutor.available:
                raise ProviderError("ИИ не настроен. Подключите модель или выберите офлайн-дискуссию.")
            # У готового урока подходящий спор уже составлен. В живом режиме
            # модель отвечает на новые реплики, а не переизобретает условие.
            opening = await battle.open_battle(self.tutor, s["source"], topic)
            if not opening.suitable:
                raise LearningError(opening.prompt)
            s["battle"] = {"topic_id": topic["id"], "source": source, "open": True, "summary": None,
                           "messages": [{"role": "tutor", "text": opening.prompt}]}
            return
        if not active or not active["open"]:
            raise LearningError("Сейчас нет открытой дискуссии.")
        messages = active["messages"]
        source = active.get("source", s["source"])
        if a.kind == "battle_finish":
            active["open"] = False
            if len(messages) == 1:
                active["summary"] = "Дискуссия завершена до первого аргумента. Пока нечего оценивать."
                return
            try:
                topic = find_topic(s, active["topic_id"])
                active["summary"] = await battle.respond(self.tutor, source, topic, messages, True)
            except ProviderError:
                active["summary"] = "Дискуссия завершена. Модель не смогла подготовить итог; реплики сохранены."
            return
        if not a.answer:
            raise LearningError("Напишите свой аргумент.")
        if len(messages) >= 13:
            raise LearningError("Для короткого формата достаточно шести реплик. Подведите итог.")
        topic = find_topic(s, active["topic_id"])
        messages.append({"role": "learner", "text": a.answer})
        reply = await battle.respond(self.tutor, source, topic, messages, False)
        messages.append({"role": "tutor", "text": reply})

    async def review_action(self, s: dict, a: Action) -> None:
        card = s.get("review_card")
        if a.kind == "review_start":
            if card:
                raise LearningError("Сначала завершите открытое повторение.")
            topic = find_topic(s, a.topic_id)
            if not topic.get("review") or not review.available(topic["review"]):
                raise LearningError("Срок повторения ещё не подошёл.")
            s["review_card"] = new_card(Question.model_validate(topic["material"]["question"]),
                                        "review", topic_id=topic["id"])
            s["review_feedback"] = None
            return
        if not card or card["id"] != a.item_id:
            raise LearningError("Карточка повторения уже изменилась.", 409)
        topic = find_topic(s, card["topic_id"])
        if a.kind == "review_later":
            topic["review"] = review.schedule(stage=topic["review"]["stage"])
            s["review_card"] = None
            s["review_feedback"] = {"title": "Отложено", "text": "Карточка будет доступна через сутки.", "tone": "neutral"}
            return
        grade, _ = await self.evaluate(s, card["question"], a)
        correct = grade.outcome == "correct"
        s["review_feedback"] = {"title": "Верно" if correct else "Разбор ответа",
                                "text": grade.feedback, "tone": "success" if correct else "neutral"}
        if grade.outcome != "uncertain":
            topic["review"] = review.after_answer(topic["review"], correct)
            s["review_card"] = None
