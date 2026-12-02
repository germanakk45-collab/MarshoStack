import asyncio
import re
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from database import Database
from models import Lesson, Turn
from schemas import (
    Action, Assessment, ChatReply, ChoiceDraft, DiscoveryDraft, GuidedDraft, Hint, OpenDraft, Plan,
    Question, RouteDraft, StartLesson, Step,
)
from services import adaptive, battle, demo, review, transcript
from services.llm import ProviderError, Tutor
from services.transcript import visible_card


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
    return adaptive.shuffle_choice(question)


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


def public_lesson(lesson: Lesson) -> dict:
    s = lesson.state
    scheduled = [t for t in s["topics"] if t.get("review")]
    current = next((t for t in s["topics"] if t["id"] == s["current"]), None)
    return {
        "id": lesson.id, "revision": lesson.revision, "busy": lesson.active_request is not None,
        "goal": s["goal"], "title": s.get("title", s["goal"]), "source": s["source"],
        "phase": s["phase"], "mode": s["mode"], "transcript": transcript.history(s),
        "adaptive": s.get("engine_version") == 2,
        "next_step": ("check" if s.get("pending_check") else "practice"
                      if current and current.get("learning", {}).get("stage") == "practice" else None),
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

    def list(self, query: str = "") -> list[dict]:
        term = query.strip().casefold()
        with Session(self.db.engine) as session:
            lessons = session.scalars(select(Lesson).order_by(Lesson.state["created"].as_float().desc()))
            result = []
            for row in lessons:
                s = row.state
                title = s.get("title", s["goal"])
                if term in title.casefold() or term in s["goal"].casefold():
                    result.append({"id": row.id, "goal": s["goal"], "source": s["source"], "title": title})
            return result

    def rename(self, lesson_id: str, title: str) -> dict:
        with self.db.write() as session:
            lesson = self.editable(session, lesson_id)
            lesson.state = {**lesson.state, "title": title}
            lesson.revision += 1
            return public_lesson(lesson)

    def delete(self, lesson_id: str) -> None:
        with self.db.write() as session:
            lesson = self.editable(session, lesson_id)
            session.execute(delete(Turn).where(Turn.lesson_id == lesson_id))
            session.delete(lesson)

    @staticmethod
    def editable(session: Session, lesson_id: str) -> Lesson:
        lesson = session.get(Lesson, lesson_id)
        if not lesson:
            raise LearningError("Чат не найден.", 404)
        if lesson.active_request:
            raise LearningError("Дождитесь ответа перед изменением чата.", 409)
        return lesson

    async def start(self, data: StartLesson) -> dict:
        state = {
            "goal": demo.GOAL if data.source == "demo" else data.goal, "source": data.source,
            "phase": "diagnosis", "mode": data.mode, "topics": [], "current": None,
            "assessment": None, "observations": [], "card": None, "feedback": None,
            "retry": 0, "created": datetime.now(timezone.utc).timestamp(),
        }
        if data.source == "live":
            title = " ".join(data.goal.split())
            state.update(engine_version=2, phase="intro", mode=data.mode or "guided", clarifications=[],
                         title=title if len(title) <= 180 else title[:179].rstrip() + "…")
        else:
            state["card"] = new_card(await self.diagnostic(state), "diagnostic")
        state["transcript"] = transcript.history(state)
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
            state["transcript"] = transcript.history(state)
            before = transcript.snapshot(state)
            await self.apply(state, action)
            transcript.record(state, before, action)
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

    @staticmethod
    def install_plan(s: dict, assessment: str, topics) -> None:
        s["assessment"] = assessment
        s["topics"] = [
            {"id": f"t{i}", "title": topic.title, "summary": topic.summary,
             "requires": [f"t{ref}" for ref in topic.requires], "material": None}
            for i, topic in enumerate(topics, 1)
        ]
        s["card"], s["phase"], s["current"] = None, "plan", s["topics"][0]["id"]

    async def probe_turn(self, s: dict, attempt: dict | None = None) -> None:
        result = await adaptive.probe(self.tutor, s, attempt)
        s["card"] = None
        if result.topics is not None:
            self.install_plan(s, result.text, result.topics)
            return
        s["_probe_text"] = result.text
        if result.question is not None:
            s["phase"] = "diagnosis"
            s["card"] = new_card(adaptive.question(result.question), "diagnostic", scope_id=result.scope_id)
        else:
            s["phase"] = "clarify"
            s["pending_clarification"] = result.text

    async def accept_profile_correction(self, s: dict, answer: str) -> bool:
        if (s.get("engine_version") != 2 or s["phase"] != "diagnosis"
                or not adaptive.declares_unfamiliar(answer)):
            return False
        s["clarifications"].append({"вопрос": "Уточнение исходных знаний", "ответ": answer})
        await self.probe_turn(s)
        return True

    async def exercise(self, s: dict, topic: dict, practice: bool = False) -> dict:
        if s.get("engine_version") == 2 and not practice:
            learning = topic.setdefault("learning", {"stage": "check", "material": [], "attempts": []})
            stage = learning["stage"]
            draft = await adaptive.lesson(self.tutor, s, topic, stage=stage, mode=s["mode"])
            full_lesson = stage == "check" and s["mode"] == "guided" and not learning.get("guided_theory")
            if full_lesson:
                learning["guided_theory"] = draft.theory
            return new_card(adaptive.question(draft.question), "practice" if stage == "practice" else "study",
                            topic_id=topic["id"], mode="discovery" if stage == "practice" else s["mode"],
                            theory=None if full_lesson else draft.theory, context=draft.context,
                            full_lesson=draft.theory if full_lesson else None,
                            main_practice=stage == "practice", ready_for_practice=draft.ready_for_practice)
        background = None
        if s["source"] == "demo":
            step = Step.model_validate(demo.step(topic["title"], s["retry"] % 2 == 1, practice))
            if not practice and s["mode"] == "discovery":
                background = demo.discovery_context(topic["title"])
            elif practice:
                background = topic["summary"]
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
                if practice:
                    task = await self.tutor.generate(
                        "practice", "Напиши выполнимую задачу с коротким открытым ответом. Не раскрывай ответ в prompt. "
                        "reference — полный правильный ответ, theory — краткое объяснение после решения.",
                        OpenDraft, context,
                    )
                    background = topic["summary"]
                else:
                    task = await self.tutor.generate(
                        "teacher", "Составь небольшую задачу на самостоятельное открытие. "
                        "context даёт исходную ситуацию, нужные определения или факты; он не раскрывает шаги и ответ. "
                        "В prompt попроси конкретный короткий открытый ответ. reference — полный эталон. "
                        "В theory объясни идею на похожем, но другом примере для перехода к обучению с объяснениями.",
                        DiscoveryDraft, context,
                    )
                    background = task.context
                step = Step(theory=task.theory, question=Question(
                    prompt=task.prompt, kind="open", options=[], correct_id=None, reference=task.reference,
                ))
        return new_card(step.question, "practice" if practice else "study", topic_id=topic["id"],
                        mode="discovery" if practice else s["mode"], theory=step.theory, context=background)

    async def apply(self, s: dict, a: Action) -> None:
        if a.kind == "next" and s["phase"] == "intro":
            await self.probe_turn(s)
        elif a.kind == "clarify":
            if s["phase"] != "clarify" or not a.answer:
                raise LearningError("Сейчас нет открытого уточняющего вопроса.")
            s["clarifications"].append({"вопрос": s.pop("pending_clarification"), "ответ": a.answer})
            await self.probe_turn(s)
        elif a.kind in {"answer", "unknown"}:
            await self.answer(s, a)
        elif a.kind == "ask":
            await self.ask(s, a)
        elif a.kind == "set_mode":
            await self.set_mode(s, a)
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
            pending_check = s.pop("pending_check", None)
            if pending_check and s["mode"] == "guided":
                s["card"] = pending_check
            else:
                card = await self.exercise(s, topic)
                if theory := card.pop("full_lesson", None):
                    s["pending_check"] = card
                    s["_theory"] = {"text": theory, "title": topic["title"]}
                else:
                    s["card"] = card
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

    async def set_mode(self, s: dict, a: Action) -> None:
        if not a.mode:
            raise LearningError("Выберите режим обучения.")
        card = s["card"]
        s["mode"] = a.mode
        if card and card["kind"] == "study" and card["mode"] != a.mode:
            if a.mode == "guided":
                card["mode"] = "guided"
            else:
                # После объяснения предлагаем другое задание, не стирая старое из переписки.
                s["retry"] += 1
                s["card"] = await self.exercise(s, find_topic(s, card["topic_id"]))
            s["feedback"] = None
        elif not card and s["phase"] in {"plan", "learning"}:
            await self.apply(s, a.model_copy(update={"kind": "next"}))

    async def ask(self, s: dict, a: Action) -> None:
        if not a.answer:
            raise LearningError("Напишите вопрос для наставника.")
        if await self.accept_profile_correction(s, a.answer):
            return
        card = s.get("review_card") or s["card"]
        if s["source"] == "demo":
            if card and card["kind"] == "study" and card.get("mode") == "guided":
                reply = ("Офлайн-пример не отвечает на произвольные вопросы. "
                         "Для текущего задания опирайтесь на пример:\n\n" + card["theory"])
            else:
                reply = ("Офлайн-пример не отвечает на произвольные вопросы. "
                         "Используйте варианты в карточке, «Не знаю» или подсказку, если она доступна. "
                         "Для свободного диалога настройте провайдер и начните новый чат.")
        else:
            recent = [{"role": item["role"], "text": item["text"]}
                      for item in s["transcript"][-12:] if item["kind"] == "message"]
            result = await self.tutor.generate(
                "teacher", "Ответь на вопрос ученика по его учебной цели. Не оценивай ответ и не меняй маршрут. "
                "Если есть открытая карточка, не выдавай решение, объясняй на другом примере или задавай "
                "наводящий вопрос. Разделяй пояснение и пример, если это улучшает ответ.",
                ChatReply, (adaptive.background(s) if s.get("engine_version") == 2 else {}) | {
                    "цель": s["goal"], "активная карточка": card["question"]["prompt"] if card else None,
                    "материал карточки": card.get("context") if card else None,
                    "видимое объяснение": card.get("theory") if card and card.get("mode") == "guided" else None,
                    "темы": [t["title"] for t in s["topics"]], "недавний диалог": recent,
                    "вопрос ученика": a.answer,
                },
            )
            reply = result.text
            if card and card.get("main_practice"):
                card["coached"] = True
        s["_reply"] = reply

    @staticmethod
    def target(s: dict, a: Action) -> dict:
        if not s["card"] or s["card"]["id"] != a.item_id:
            raise LearningError("Это задание уже изменилось. Обновите урок.", 409)
        return s["card"]

    async def evaluate(self, s: dict, card: dict, a: Action) -> tuple[Assessment, str]:
        q = card["question"]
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
            "teacher", "Проверь открытый ответ по зафиксированному эталону. Принимай равноценные объяснения и "
            "решения, даже если они сформулированы иначе. Не оценивай незапрошенные детали. При существенной ошибке "
            "верни incorrect, если ответ неоднозначен — uncertain. Кратко назови первое место расхождения или "
            "попроси уточнить, не выдавая готовое решение. При correct объясни, что в рассуждении сработало.",
            Assessment, {"цель": s["goal"], "вопрос": q["prompt"], "исходные данные": card.get("context"),
                         "закрытый эталон": q["reference"],
                         "ответ ученика": a.answer},
        )
        return grade, a.answer

    async def answer(self, s: dict, a: Action) -> None:
        card = self.target(s, a)
        unsure = a.kind == "unknown" or (card["kind"] == "diagnostic" and a.answer
                                         and a.answer.casefold().strip().rstrip(".!") == "не знаю")
        if not unsure and card["kind"] == "diagnostic" and card["question"]["kind"] == "open":
            if await self.accept_profile_correction(s, a.answer):
                return
            if s.get("engine_version") == 2:
                if not a.answer:
                    raise LearningError("Введите ответ.")
                await self.probe_turn(s, {"вопрос": card["question"]["prompt"],
                                          "эталон": card["question"]["reference"], "ответ": a.answer,
                                          "навык": card.get("scope_id")})
                return
        if unsure:
            grade, text = Assessment(outcome="uncertain", feedback="Ответ пока не известен."), "Не знаю"
        else:
            grade, text = await self.evaluate(s, card, a)
        if card["kind"] == "diagnostic":
            observation = {"question": card["question"]["prompt"], "answer": text, "outcome": grade.outcome}
            if s.get("engine_version") == 2:
                s["observations"].append(observation | {"kind": card["question"]["kind"],
                                                         "scope_id": card.get("scope_id")})
                await self.probe_turn(s)
                return
            s["observations"].append(observation)
            if len(s["observations"]) < 2:
                s["card"] = new_card(await self.diagnostic(s), "diagnostic")
                return
            plan = await self.make_plan(s)
            self.install_plan(s, plan.assessment, plan.topics)
            return

        topic = find_topic(s, card["topic_id"])
        if s.get("engine_version") == 2 and (card["kind"] == "study" or card.get("main_practice")):
            await self.adaptive_answer(s, a, topic, card, grade, text)
            return
        if unsure:
            if card["mode"] == "discovery" and len(card["hints"]) < 3:
                await self.add_hint(s, a)
                s["feedback"] = None
                return
            if card["kind"] == "study" and card["mode"] == "discovery":
                card["mode"] = s["mode"] = "guided"
                s["feedback"] = None
                return
            s["feedback"] = {"tone": "neutral", "title": "Разберём этот шаг", "text": card["theory"]}
            s["card"] = None
            s["retry"] += 1
            return
        if grade.outcome == "correct":
            s["feedback"] = {"tone": "success", "title": "Верно", "text": grade.feedback,
                             "theory": card["theory"] if card["mode"] == "discovery" else None}
            s["card"] = None
            if card["kind"] == "study":
                topic["material"] = {"theory": card["theory"], "question": card["question"],
                                     "context": card.get("context")}
                self.advance_topic(s, topic)
        elif grade.outcome == "uncertain":
            card["last_attempt"] = text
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

    @staticmethod
    def advance_topic(s: dict, topic: dict) -> None:
        topic["review"] = review.schedule()
        s["current"] = next((t["id"] for t in s["topics"] if not t["material"]), None)
        s["phase"] = "learning" if s["current"] else "complete"
        s["retry"] = 0

    async def adaptive_answer(self, s: dict, a: Action, topic: dict, card: dict,
                              grade: Assessment, text: str) -> None:
        practice = card.get("main_practice", False)
        learning = topic["learning"]
        learning["attempts"] = (learning["attempts"] + [{
            "этап": learning["stage"], "вопрос": card["question"]["prompt"], "ответ": text,
            "результат": grade.outcome, "пояснение": grade.feedback,
        }])[-8:]
        if card.get("theory") and (card["mode"] == "guided" or grade.outcome == "correct"):
            material = learning["material"]
            if card["theory"] not in material:
                learning["material"] = (material + [card["theory"]])[-8:]

        if a.kind == "unknown":
            if card["mode"] == "discovery" and len(card["hints"]) < 3:
                await self.add_hint(s, a)
                s["feedback"] = None
                return
            if not practice and card["mode"] == "discovery":
                card["mode"] = s["mode"] = "guided"
                s["feedback"] = None
                return
            s["feedback"] = {"tone": "neutral", "title": "Разберём этот шаг",
                             "text": card["theory"] or card["question"]["reference"]}
            s["card"] = None
            return

        if grade.outcome == "correct":
            s["feedback"] = {"tone": "success", "title": "Верно", "text": grade.feedback,
                             "theory": card["theory"] if card["mode"] == "discovery" else None}
            s["card"] = None
            if practice and (card.get("coached") or card["hints"]):
                s["feedback"]["title"] = "Теперь самостоятельно"
            elif practice:
                material = ([learning["guided_theory"]] if learning.get("guided_theory") else []) + learning["material"]
                topic["material"] = {"theory": "\n\n".join(material), "question": card["question"],
                                     "context": card.get("context")}
                self.advance_topic(s, topic)
            elif card["ready_for_practice"]:
                learning["stage"] = "practice"
            return

        card["last_attempt"] = text
        if grade.outcome == "uncertain":
            title = "Уточните ответ"
        elif practice or card["mode"] == "discovery":
            title = "Ещё одна попытка"
            if practice:
                card["coached"] = True
        else:
            title = "Разберём этот шаг"
            s["card"] = None
        s["feedback"] = {"tone": "neutral", "title": title, "text": grade.feedback}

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
                "practice", "Дай одну короткую подсказку без ответа. Уровень 1 — на что обратить внимание, "
                "уровень 2 — какой метод выбрать, уровень 3 — конкретный промежуточный шаг. "
                "Учитывай последнюю попытку и не повторяй предыдущие подсказки.",
                Hint, {"задача": card["question"]["prompt"], "тема": topic["summary"],
                       "исходные данные": card.get("context"),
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
                active["summary"] = "Дискуссия завершена. Можно вернуться к учебному заданию."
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
                                        "review", topic_id=topic["id"], context=topic["material"].get("context"))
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
        if a.kind == "review_unknown":
            topic["review"] = review.after_answer(topic["review"], False)
            s["review_card"] = None
            s["review_feedback"] = {"title": "Разбор повторения", "text": topic["material"]["theory"], "tone": "neutral"}
            return
        grade, _ = await self.evaluate(s, card, a)
        correct = grade.outcome == "correct"
        s["review_feedback"] = {"title": "Верно" if correct else "Разбор ответа",
                                "text": grade.feedback, "tone": "success" if correct else "neutral"}
        if grade.outcome != "uncertain":
            topic["review"] = review.after_answer(topic["review"], correct)
            s["review_card"] = None
