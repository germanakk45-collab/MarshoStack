import re
from secrets import SystemRandom
from typing import Literal

from schemas import (
    BeginnerTurn, Choice, ClarifyTurn, ContextExerciseOutput, GuidedLessonDraft, LessonDraft,
    Mode, PlanOnlyTurn, ProbeTurn, Question, QuestionDraft,
)
from services.llm import ProviderError, Tutor
from services import probe_scope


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


async def probe(tutor: Tutor, state: dict, attempt: dict | None = None) -> ProbeTurn:
    clarifications = state["clarifications"]
    observations = state["observations"]
    declarations = [state["goal"], *(item["ответ"] for item in clarifications)]
    profile = await probe_scope.extract(tutor, state)
    declared = probe_scope.scopes(profile, state)
    if declared:
        state["entry_level"] = "experienced"
    elif any(explicit_beginner(text) for text in declarations) or (
        profile.get("unfamiliar") and not profile.get("difficulties")
    ):
        state["entry_level"] = "beginner"
    details = (compact(clarifications[:-1], 7) + clarifications[-1:] if state["phase"] == "clarify"
               else compact(clarifications, 8))
    context = {"цель": state["goal"], "уточнения": details, "наблюдения": compact(observations, 12),
               "профиль ученика": profile}
    route = (
        "При plan сразу заполни topics: минимальный связанный маршрут от необходимых основ к цели, "
        "не переучивая явно знакомое. В requires укажи номера необходимых более ранних тем начиная с 1. "
        "В text дай короткое обоснование. Не заменяй topics текстовым списком."
    )
    if declared:
        result = await probe_scope.next_turn(tutor, state, profile, declared, attempt, route, context)
    elif state.get("entry_level") == "beginner":
        result = await tutor.generate(
            "probe", "Уровень уже известен: ученик начинает с нуля в целевой дисциплине. Никаких вопросов "
            "по предмету и повторных вопросов об уровне. Если цель понятна, сразу plan. Прощупывать знания "
            "не нужно. Только если без уточнения самой цели невозможно выбрать первый урок, верни clarify: "
            "один вопрос о желаемом результате, понятный без знания предмета. " + route,
            BeginnerTurn, context | {"уровень": "с нуля"},
        )
    elif clarifications or state["phase"] == "diagnosis":
        result = await tutor.generate(
            "probe", "Нет заявленных навыков, которые можно безопасно проверять. Включи нужную базу в план, "
            "не принимай цель за опыт и не строй маршрут на непроверенных знаниях. " + route,
            PlanOnlyTurn, context,
        )
    else:
        result = await tutor.generate(
            "probe", "Задай один короткий уточняющий вопрос: с чем ученик уже знаком; если неясен и желаемый "
            "результат, уточни также направление. Не устраивай предметный тест.", ClarifyTurn, context,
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
    r"\b[^.!?,;]{0,80}(?<!не )\bс (?:абсолютного )?нуля\b"
)
SHORT_SUBJECT_FROM_ZERO = re.compile(r"(?:[\w+#-]+ ){1,3}(?<!не )с нуля[.!]?")
NO_KNOWLEDGE = re.compile(r"\bничего не знаю\b([^.!?,;]*)")
ABOUT_APP = re.compile(r"\b(?:ваш(?:ем|ей|их|его|у)|эт(?:ом|ой|их)) (?:курс|сайт|приложен|платформ|сервис)\w*\b")
UNFAMILIAR = re.compile(
    r"\b(?:не (?:изуча(?:л[аи]?|ли)|проходи(?:л[аи]?|ли)|знаком[аы]?|работа(?:л[аи]?|ли))\b"
    r"|не знаю\s+(?!как\b|что\b|почему\b|зачем\b)\w+)"
)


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


def declares_unfamiliar(text: str) -> bool:
    return explicit_beginner(text) or bool(UNFAMILIAR.search(" ".join(text.casefold().split())))


def compact(items: list[dict], count: int, limit: int = 1800) -> list[dict]:
    return [{key: value if not isinstance(value, str) or len(value) <= limit else value[:limit] + "…"
             for key, value in item.items()} for item in items[-count:]]


def background(state: dict) -> dict:
    return {
        "цель": state["goal"],
        "уровень": state.get("entry_level"),
        "профиль ученика": state.get("learner_profile"),
        "уточнения": compact(state["clarifications"], 6),
        "наблюдения": compact(state["observations"], 8),
        "маршрут": [{"тема": item["title"], "фокус": item["summary"], "освоено": item["material"] is not None}
                    for item in state["topics"]],
    }


async def lesson(tutor: Tutor, state: dict, topic: dict, *,
                 stage: Literal["check", "context", "practice"], mode: Mode) -> LessonDraft:
    learning = topic["learning"]
    prior = [event["card"] for event in state["transcript"] if event["kind"] == "card"
             and event["card"]["topic_id"] == topic["id"]]
    prior_prompts = [card["prompt"] for card in prior]
    if stage == "context":
        if mode != "guided" or not learning.get("guided_theory"):
            raise ProviderError("Для контекстного задания нужен уже показанный урок Guided.")
        exercise = await tutor.generate(
            "teacher", "Урок уже показан. Дай одно промежуточное упражнение с поддержкой: перенеси идею урока "
            "в новую конкретную ситуацию. Это не самостоятельное испытание. Единственный источник знаний — "
            "полный урок текущей темы. Прежние вопросы даны только для исключения повторов. Не добавляй методов, "
            "терминов или слов, которых ученик не изучил. В context изложи ситуацию и все исходные данные, "
            "в prompt попроси выполнить одно понятное действие. Дай эталон и критерии равноценного решения "
            "только в reference. Не выдавай решение, подсказки или новый урок в context и prompt.",
            ContextExerciseOutput, {"этап": stage, "режим": mode, "полный урок текущей темы": learning["guided_theory"],
                                    "прежние вопросы": prior_prompts[-6:]},
        )
        return fresh_question(exercise.to_draft(), prior_prompts)
    recent = [{"role": event["role"], "text": event["text"]} for event in state["transcript"][-12:]
              if event["kind"] == "message" and event.get("channel") != "lesson"]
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
                "Напиши законченную главу учебника по текущей теме с точным академическим названием. "
                "Свяжи абзацы: дай определения при первом употреблении понятий, объясни принцип, почему он "
                "работает и когда применим. Подробно разбери несколько разных примеров: от исходных данных "
                "через ход рассуждений до результата. Где уместно, покажи типичную ошибку, её причину и "
                "исправление. Заверши главу выводами, которые помогут применить изученное. Структуру и глубину "
                "выбирай по предмету и уровню ученика; известное не переучивай. Для программирования покажи "
                "рабочий код в ограждённых блоках Markdown с языком, отдельно укажи вывод или наблюдаемый "
                "результат и объясни его. Для иностранного языка покажи произношение новых слов или фраз, "
                "разъясни грамматику на изученной лексике, приведи примеры с переводом; используй таблицы "
                "для сопоставления форм или слов и значений там, где это помогает. Не переноси эти форматы "
                "на несвязанные дисциплины. Ученик должен решить проверку и практику, опираясь на сам урок. "
                "Не вставляй вопросы в главу: приложение покажет question после неё. "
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
        "предыдущие попытки": compact(learning["attempts"], 5),
        "недавний диалог": compact(recent, 6),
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
    return fresh_question(result, prior_prompts)


def fresh_question(result: LessonDraft, prior_prompts: list[str]) -> LessonDraft:
    if result.question.prompt.casefold() in {prompt.casefold() for prompt in prior_prompts}:
        raise ProviderError("Модель повторила прежнее задание. Попробуйте ещё раз.")
    return result
