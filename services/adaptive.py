from secrets import SystemRandom

from schemas import Choice, ProbeTurn, Question, QuestionDraft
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
