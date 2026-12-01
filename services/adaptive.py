from secrets import SystemRandom
from typing import Literal

from schemas import Choice, LessonDraft, Mode, ProbeTurn, Question, QuestionDraft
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
    result = await tutor.generate(
        "probe", "Выбери один следующий ход: clarify — один естественный вопрос без правильного ответа; "
        "probe — один диагностический вопрос с закрытым эталоном; plan — короткое резюме доказательств "
        "и персональный маршрут (topics). В requires укажи номера необходимых предыдущих тем, начиная с 1. "
        "В карточке choice перечисли три разных варианта, правильный первый, reference объясняет его; "
        "для open не ставь варианты, а в reference укажи конкретный эталон. Не включай эталон в text или prompt. "
        "При probe поле text — короткое введение к карточке, не дублирующее её вопрос.",
        ProbeTurn, {"цель": state["goal"], "уточнения": clarifications[-12:], "наблюдения": observations[-16:]},
    )
    if result.kind in {"clarify", "probe"}:
        proposed = result.question.prompt if result.question else result.text
        previous = [item["вопрос"] for item in clarifications] + [item["question"] for item in observations]
        if proposed.casefold() in {item.casefold() for item in previous}:
            raise ProviderError("Модель повторила прежний вопрос. Попробуйте ещё раз.")
    return result


def background(state: dict) -> dict:
    return {
        "цель": state["goal"],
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
        instruction = (
            "Проведи один шаг обучения, используя данные ученика. theory содержит одну идею, "
            "конкретный разобранный пример и связь с тем, что уже понятно. question проверяет именно этот шаг "
            "на другом примере. Чередуй смысловые открытые вопросы и задания с правдоподобным выбором по уместности. "
            "Для choice верный вариант первый, reference объясняет его; для open options пуст, reference — эталон. "
            "Если режим guided, theory видна до вопроса, context необязателен. Если discovery, "
            "context обязателен и даёт все исходные факты, но не решение, а theory будет доступна по запросу "
            "или после ответа. Для discovery составь открытое задание. "
            "ready_for_practice=true, если успешное прохождение этой проверки даст достаточно основ "
            "для практики по теме. Иначе оставь false и на следующем шаге продвинься на одну идею."
        )
    result = await tutor.generate(role, instruction, LessonDraft, background(state) | {
        "текущая тема": topic["title"], "фокус темы": topic["summary"], "режим": mode, "этап": stage,
        "теория текущей темы": learning["material"],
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
        valid = result.theory and (mode != "discovery" or (result.context and result.question.kind == "open"))
    if not valid:
        raise ProviderError("Модель вернула неподходящий тип задания. Попробуйте ещё раз.")
    if result.question.prompt.casefold() in {item["prompt"].casefold() for item in prior}:
        raise ProviderError("Модель повторила прежнее задание. Попробуйте ещё раз.")
    return result
