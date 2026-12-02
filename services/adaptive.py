import re
from secrets import SystemRandom
from typing import Literal

from schemas import BeginnerTurn, Choice, GuidedLessonDraft, LessonDraft, Mode, ProbeTurn, Question, QuestionDraft
from services.llm import ProviderError, Tutor


def shuffle_choice(item: Question) -> Question:
    options = list(item.options)
    SystemRandom().shuffle(options)
    correct = item.correct_id
    keyed = [(new_id, option) for new_id, option in zip("abc", options)]
    return Question(
        prompt=item.prompt, kind="choice", reference=item.reference,
        correct_id=next(new_id for new_id, option in keyed if option.id == correct),
        options=[Choice(id=new_id, text=option.text) for new_id, option in keyed],
    )


def question(draft: QuestionDraft) -> Question:
    if draft.kind == "open":
        return Question(prompt=draft.prompt, kind="open", options=[], correct_id=None, reference=draft.reference)
    return shuffle_choice(Question(
        prompt=draft.prompt, kind="choice", correct_id="a", reference=draft.reference,
        options=[Choice(id=option_id, text=text) for option_id, text in zip("abc", draft.options)],
    ))


async def probe(tutor: Tutor, state: dict) -> ProbeTurn:
    clarifications = state["clarifications"]
    observations = state["observations"]
    declarations = [state["goal"], *(item["ответ"] for item in clarifications)]
    if any(explicit_beginner(text) for text in declarations):
        state["entry_level"] = "beginner"
    context = {"цель": state["goal"], "уточнения": clarifications[-12:], "наблюдения": observations[-16:]}
    route = (
        "При plan сразу заполни topics: минимальный связанный маршрут от необходимых основ к цели, "
        "не переучивая явно знакомое. В requires укажи номера необходимых более ранних тем начиная с 1. "
        "В text дай короткое обоснование. Не заменяй topics текстовым списком."
    )
    result = None
    if state.get("entry_level") != "beginner":
        result = await tutor.generate(
            "probe", "Выбери clarify — только недостающее уточнение цели или уровня; probe — один вопрос "
            "об имеющемся опыте, только если ответ меняет маршрут; plan — как только ясно, с чего начать. "
            "Укажи level=beginner, если пользователь явно не знаком с дисциплиной; в этом случае не используй probe. "
            "Не спрашивай то, что уже есть в цели, уточнениях или наблюдениях. В карточке choice три разных варианта, "
            "правильный первый, reference объясняет его; для open options пуст, reference — эталон. "
            "Не включай эталон в text или prompt. " + route,
            ProbeTurn, context,
        )
        if result.level in {"beginner", "experienced"}:
            state["entry_level"] = result.level
    if result is None or (state.get("entry_level") == "beginner" and result.kind == "probe"):
        result = await tutor.generate(
            "probe", "Уровень уже известен: ученик начинает с нуля в целевой дисциплине. Никаких вопросов "
            "по предмету и повторных вопросов об уровне. Если цель понятна, сразу plan. Прощупывать знания "
            "не нужно. Только если без уточнения самой цели невозможно выбрать первый урок, верни clarify: "
            "один вопрос о желаемом результате, понятный без знания предмета. " + route,
            BeginnerTurn, context | {"уровень": "с нуля"},
        )
    if result.kind in {"clarify", "probe"}:
        proposed = result.question.prompt if result.question else result.text
        previous = [item["вопрос"] for item in clarifications] + [item["question"] for item in observations]
        if proposed.casefold() in {item.casefold() for item in previous}:
            raise ProviderError("Модель повторила прежний вопрос. Попробуйте ещё раз.")
    return result


BEGINNER = re.compile(
    r"(?<!не )\b(?:(?:полный|абсолютный|полная|абсолютная) нович(?:ок|ка)|"
    r"я нович(?:ок|ка) (?:в|по)\b|никогда не изуча(?:л|ла|ли)(?! бы)\b|"
    r"(?:complete|absolute|total) beginner|(?:learn|learning) [^.!?,;]{0,80}from scratch)\b"
)
LEARNING_FROM_ZERO = re.compile(
    r"(?<!не )\b(?:изуч\w*|уч[иуе]\w*|выуч\w*|науч\w*|осво\w*|разобраться|нач(?:ина\w*|ать|ну))"
    r"\b[^.!?,;]{0,80}(?<!не )\bс нуля\b"
)
SHORT_SUBJECT_FROM_ZERO = re.compile(r"(?:[\w+#-]+ ){1,3}(?<!не )с нуля[.!]?")
NO_KNOWLEDGE = re.compile(r"\bничего не знаю\b([^.!?,;]*)")
ABOUT_APP = re.compile(r"\b(?:ваш(?:ем|ей|их|его|у)|эт(?:ом|ой|их)) (?:курс|сайт|приложен|платформ|сервис)\w*\b")


def explicit_beginner(text: str) -> bool:
    normalized = " ".join(text.casefold().split())
    if any(not ABOUT_APP.search(match[1]) for match in NO_KNOWLEDGE.finditer(normalized)):
        return True
    short_subject = SHORT_SUBJECT_FROM_ZERO.fullmatch(normalized)
    if short_subject and not re.search(r"\b(?:сдел|созда|собра|напис|постро|дела|пиш|стро|проектир)\w*",
                                      normalized):
        return True
    return bool(BEGINNER.search(normalized) or LEARNING_FROM_ZERO.search(normalized) or
                re.fullmatch(r"(?:(?:я )?новичок|с нуля)[.!]?", normalized))


def background(state: dict) -> dict:
    return {
        "цель": state["goal"],
        "уровень": state.get("entry_level"),
        "уточнения": state["clarifications"][-8:],
        "наблюдения": state["observations"][-12:],
        "маршрут": [{"тема": item["title"], "фокус": item["summary"], "освоено": item["material"] is not None}
                    for item in state["topics"]],
    }


async def lesson(tutor: Tutor, state: dict, topic: dict, *,
                 stage: Literal["check", "practice"], mode: Mode) -> LessonDraft:
    learning = topic["learning"]
    prior = [event["card"] for event in state["transcript"] if event["kind"] == "card"
             and event["card"]["topic_id"] == topic["id"]]
    recent = [{"role": event["role"], "text": event["text"]} for event in state["transcript"][-12:]
              if event["kind"] == "message"]
    schema = LessonDraft
    if stage == "practice":
        role = "practice"
        instruction = (
            "Поставь одну самостоятельную практическую задачу в новом контексте. question.kind=open, "
            "в context только исходные данные, theory оставь null, ready_for_practice=false. "
            "У задачи есть наблюдаемый результат и она решается изученным. В reference заранее зафиксируй "
            "эталон и критерии равноценного решения. Не раскрывай эталон в context или prompt."
        )
    else:
        role = "teacher"
        if mode == "guided" and not learning.get("guided_theory"):
            schema = GuidedLessonDraft
            instruction = (
                "Напиши в theory один законченный урок только по текущей теме, не короткий фрагмент. "
                "Название уже есть в карте. Используй заголовки Markdown для смысловых частей, "
                "разъясни термины и принцип работы, приведи конкретный пример и пошагово разбери его. "
                "Если полезно, добавь типичные ошибки, таблицу или блок кода; кратко закрепи главное. "
                "Не растягивай и не урезай урок до шаблонного числа разделов. Для новичка введи все нужные "
                "термины и не предполагай опыта в предмете; известные смежные навыки не переучивай. "
                "Урок должен сам дать ученику инструменты для проверки и практики. Не вставляй проверочные вопросы "
                "в theory: приложение покажет question только после урока. "
            )
        elif mode == "guided":
            instruction = (
                "Составь следующую проверку только по уже предоставленному уроку. Не пересказывай его. "
                "В theory дай лишь точечное пояснение к предыдущему затруднению, если оно было, иначе null. "
            )
        else:
            instruction = (
                "Поставь одну открытую выполнимую задачу для Discovery. context обязателен и даёт все исходные "
                "факты без решения; в theory — скрытое объяснение идеи на другом примере. "
            )
        instruction += (
            "Проверяй понимание на другом примере; выбирай открытый формат или сравнимые варианты по уместности. "
            "Для choice верный вариант первый, reference объясняет его; для open options пуст, reference — эталон. "
            "ready_for_practice=true, если успешное прохождение этой проверки даст достаточно основ "
            "для практики по теме. Иначе оставь false и предложи другую проверку по материалу урока на следующем шаге."
        )
    result = await tutor.generate(role, instruction, schema, background(state) | {
        "текущая тема": topic["title"], "фокус темы": topic["summary"], "режим": mode, "этап": stage,
        "полный урок текущей темы": learning.get("guided_theory"),
        "пояснения текущей темы": learning["material"],
        "предыдущие попытки": learning["attempts"],
        "недавний диалог": recent,
        "ранее показанные карточки": [
            {"вопрос": card["prompt"], "теория": card["theory"], "контекст": card["context"]}
            for card in prior[-6:]
        ],
    })
    if stage == "practice":
        valid = result.question.kind == "open" and not result.theory and not result.ready_for_practice
    else:
        valid = mode != "discovery" or (result.theory and result.context and result.question.kind == "open")
    if not valid:
        raise ProviderError("Модель вернула неподходящий тип задания. Попробуйте ещё раз.")
    if result.question.prompt.casefold() in {item["prompt"].casefold() for item in prior}:
        raise ProviderError("Модель повторила прежнее задание. Попробуйте ещё раз.")
    return result
