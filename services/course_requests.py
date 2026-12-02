"""Supplemental course-player blocks. Only the main course practice can award mastery."""

import re
from typing import Literal
from uuid import uuid4

from pydantic import model_validator

from schemas import Action, StrictModel
from services.courses import delivered_topics
from services.llm import ProviderError, Tutor


class BlockDraft(StrictModel):
    kind: Literal["explanation", "example", "exercise", "question", "route"]
    title: str
    body: str
    prompt: str | None
    reference: str | None

    @model_validator(mode="after")
    def usable(self):
        interactive = self.kind in {"exercise", "question"}
        if not (self.title.strip() and self.body.strip()):
            raise ValueError("A block needs a title and body")
        for field in (self.prompt, self.reference):
            if (interactive and not (field and field.strip())) or (not interactive and field is not None):
                raise ValueError("Only interactive blocks require a prompt and a private reference")
        return self


class CourseBlocks(StrictModel):
    blocks: list[BlockDraft]

    @model_validator(mode="after")
    def nonempty(self):
        if not self.blocks:
            raise ValueError("Supply the requested learning material")
        return self


class BlockGrade(StrictModel):
    outcome: Literal["correct", "incorrect", "uncertain"]
    feedback: str

    @model_validator(mode="after")
    def has_feedback(self):
        if not self.feedback.strip():
            raise ValueError("Give actionable feedback")
        return self


def _activity(state):
    battle = state.get("battle") or {}
    if battle.get("open"):
        return "battle", battle
    if state.get("review_card"):
        return "review", state["review_card"]
    return "lesson", state.get("card") or {}


def _context(state, topic, shown, route, request, activity, item):
    visible = None
    discussion = None
    if item.get("topic_id") == topic["id"]:
        if activity == "battle":
            opening, *replies = item["messages"]
            discussion = {"thesis": opening["text"], "recent_turns": [
                {"role": m["role"], "text": m["text"][:1800]} for m in replies[-6:]
            ]}
        else:
            q = item["question"]
            visible = {"kind": item["kind"], "prompt": q["prompt"], "options": q["options"], "context": item.get("context"),
                       "hints": item["hints"], "theory": item.get("theory") if item.get("mode") == "guided" else None}
    recent = [e for e in state.get("transcript", []) if e.get("kind") == "message"
              and e.get("channel") == "mentor" and e["text"] != state.get("goal")]
    learning = topic.get("learning", {})
    previous = [b for b in state.get("learning_blocks", []) if b["topic_id"] == topic["id"]]
    # Feedback can quote the answer key. Send only what was asked, what the
    # learner actually wrote, and the outcome, preserving code formatting.
    attempts = [{key: a[source][:1800] for key, source in (
        ("prompt", "вопрос"), ("answer", "ответ"), ("outcome", "результат")
    ) if isinstance(a.get(source), str)} for a in learning.get("attempts", [])[-5:]]
    return {
        "request": request, "course": state.get("course_id"), "language": state.get("language"),
        "topic_id": topic["id"], "topic": topic["title"], "focus": topic["summary"], "visible_lesson": shown["notebook"],
        "route": [{k: t[k] for k in ("id", "title", "status")} for t in route],
        "provided_material": state.get("provided_material"), "shown_exercises": shown["note_tasks"][-6:],
        "card": visible, "battle": discussion,
        "progress": {"stage": learning.get("stage"), "mastered": bool(topic.get("material")),
                     "current": topic["id"] == state["current"], "phase": state["phase"],
                      "recent_attempts": attempts},
        "previous_blocks": [{k: b.get(k) for k in ("kind", "title", "body", "prompt", "feedback")}
                            for b in previous[-8:]],
        "recent_turns": [{"role": e["role"], "text": e["text"]} for e in recent[-8:]],
    }


_REQUEST = (
    "Ответь на учебный запрос прямо материалом курса. Используй язык обучения и язык, явно запрошенный "
    "учеником; в языковом курсе приводи естественные фразы на изучаемом языке с пояснениями на языке урока. "
    "Каждому блоку дай краткий предметный заголовок title на языке пояснения. В body пиши абзацами Markdown, "
    "разделяя их пустой строкой; для программирования показывай код на изучаемом языке в ограждённых блоках, "
    "поясняя результат на конкретных данных. Без приветствий и вводных "
    "реплик. Выбирай только запрошенные блоки: explanation — разбор идеи, example — новый разобранный пример, "
    "exercise — практическая задача, question — вопрос на понимание, route — пояснение о порядке обучения. "
    "Для exercise/question дай исходные данные в body, отдельный prompt и закрытый reference для проверки; "
    "для остальных prompt и reference равны null. Не дублируй показанное. По просьбе усложни задачу новым "
    "условием на изученную идею. Опирайся на видимый урок, предоставленный материал и предыдущие попытки. "
    "Не требуй неизвестных предпосылок, не повторяй личные цели, не раскрывай ответы на открытые задания. "
    "Опирайся на указанную topic_id; список глав нужен для ориентации, а не для преподавания непоказанных "
    "тем. Запрос перехода не изменяет маршрут: новая глава открывается после самостоятельной основной практики."
)


def _check_private(text, references):
    for ref in filter(None, references):
        if re.search(r"(?<!\w)" + re.escape(ref.strip()) + r"(?!\w)", text, re.IGNORECASE):
            raise ProviderError("В учебном тексте оказался закрытый ответ. Попробуйте ещё раз.")


def _save(state, topic_id, drafts):
    blocks = state.setdefault("learning_blocks", [])
    reply = []
    for draft in drafts:
        block = next((b for b in blocks if b["topic_id"] == topic_id and b["kind"] == draft.kind
                      and (b["body"], b.get("prompt"), b.get("reference")) ==
                          (draft.body, draft.prompt, draft.reference)), None)
        if block is None:
            block = draft.model_dump() | {"id": str(uuid4()), "topic_id": topic_id,
                                          "resolved": False, "feedback": None}
            blocks.append(block)
        text = "\n\n".join(filter(None, (block["title"], block["body"], block["prompt"])))
        if text not in reply:
            reply.append(text)
    state["_reply"] = "\n\n".join(reply)
    activity, item = _activity(state)
    state["request_focus"] = {"topic_id": topic_id, "activity": activity,
                              "anchor": item.get("topic_id") or state["current"]}


def _local_block(state, key, title, body, kind="route"):
    _save(state, key, [BlockDraft(kind=kind, title=title, body=body, prompt=None, reference=None)])


_PREVIOUS = r"\b(?:предыдущ|прошл)(?:ую|ая|ей|ой)\s+(?:глав|тем)[ауые]\b"
_PREVIOUS_COMMAND = re.compile(
    r"(?:(?:пожалуйста,? )?(?:(?:можно(?: ли)?|хочу|давай(?:те)?) )?(?:еще раз )?"
    r"(?:повтори(?:ть|м|те)?|покажи(?:те)?|показать|открыть|открой(?:те)?|откроем|верн(?:емся|уться) к) )?"
    + _PREVIOUS + r"(?:,?\s+пожалуйста)?"
)
_THIS_TOPIC = re.compile(r"\b(?:эт(?:ой|у|а)|данн(?:ой|ую))\s+(?:глав[аеуы]|тем[аеуы])\b")


async def handle(tutor: Tutor, state: dict, action: Action) -> None:
    # Learning owns error handling and imports this action handler.
    from services.learning import LearningError

    answer = action.answer.strip()
    if not answer:
        raise LearningError("Введите ответ." if action.kind == "block_answer" else "Напишите учебный запрос.")
    if action.kind == "block_answer":
        block = next((b for b in state.get("learning_blocks", []) if b["id"] == action.item_id), None)
        if (not block or block["kind"] not in {"exercise", "question"} or block["resolved"]
                or (action.topic_id is not None and action.topic_id != block["topic_id"])):
            raise LearningError("Это задание недоступно для ответа.", 409)
        grade = await tutor.generate(
            "teacher", "Сопоставь смысл ответа с закрытым эталоном именно этого задания. Принимай равноценные "
            "формулировки, соблюдая требуемый язык. При ошибке назови, что исправить, при неоднозначности "
            "попроси уточнить; не цитируй эталон. Дай feedback на языке пояснений задания без вступления.",
            BlockGrade, {"context": block["body"], "prompt": block["prompt"], "reference": block["reference"],
                         "answer": answer},
        )
        _check_private(grade.feedback, [block["reference"]])
        block.update(feedback=grade.feedback, resolved=grade.outcome == "correct")
        state["_reply"] = grade.feedback
        return
    if action.kind != "ask":
        raise LearningError("Неизвестный учебный запрос.")

    if not state["topics"]:
        body = {"clarify": "Ответьте на уточняющий вопрос, чтобы составить маршрут.",
                "diagnosis": "Ответьте на текущий вопрос диагностики. После диагностики появятся главы курса."
                }.get(state["phase"], "Начните занятие, чтобы составить маршрут и открыть первую главу.")
        _local_block(state, None, "Как открыть первую главу", body)
        return

    route = list(delivered_topics(state))
    current = state["current"]
    anchor = current or route[-1]["id"]
    activity, item = _activity(state)
    displayed = item.get("topic_id") or anchor
    key = action.topic_id or displayed
    command = " ".join(answer.casefold().replace("ё", "е").rstrip(".!?").split())
    focus = state.get("request_focus") or {}
    if (key == displayed and _THIS_TOPIC.search(command) and focus.get("activity") == activity
            and focus.get("anchor") == (item.get("topic_id") or current)):
        key = focus.get("topic_id") or key
    shown = next((t for t in route if t["id"] == key), None)
    next_step = ("Модуль пройден. Можно открыть продолжение курса." if state["phase"] == "complete" else
                 "Чтобы открыть следующую главу, завершите самостоятельную практику текущей темы.")
    if not shown or shown["status"] == "unseen":
        _local_block(state, anchor, "Доступные главы", "Выберите текущую или пройденную тему. " + next_step)
        return

    if command in {"следующая глава", "следующая тема", "следующий уровень", "перейдем к следующей главе"}:
        _local_block(state, anchor, "Следующая глава", next_step)
        return

    if re.search(_PREVIOUS, command):
        if shown["status"] != "mastered":
            shown = next((t for t in reversed(route[:route.index(shown)]) if t["status"] == "mastered"), None)
        if not shown:
            _local_block(state, anchor, "Повторение главы", "Это первая доступная глава. Продолжайте текущую тему.")
            return
        key = shown["id"]
        if _PREVIOUS_COMMAND.fullmatch(command):
            saved = next((b for b in reversed(shown["blocks"]) if b["kind"] in {"explanation", "example"}), None)
            if not shown["notebook"] and saved:
                _local_block(state, shown["id"], saved["title"], saved["body"], saved["kind"])
            else:
                _local_block(state, key, shown["title"], shown["notebook"] or shown["summary"], "explanation")
            return

    topic = next(t for t in state["topics"] if t["id"] == key)
    context = _context(state, topic, shown, route, answer, activity, item)
    result = await tutor.generate("teacher", _REQUEST, CourseBlocks, context)
    references = [b.reference for b in result.blocks]
    card = item if activity != "battle" and item.get("topic_id") == key else {}
    if card and card["question"]["kind"] == "open":
        references.append(card["question"]["reference"])
    for b in result.blocks:
        _check_private("\n\n".join(filter(None, (b.title, b.body, b.prompt))), references)
    _save(state, key, result.blocks)
    if card.get("main_practice") and any(b.kind != "route" for b in result.blocks):
        card["coached"] = True
