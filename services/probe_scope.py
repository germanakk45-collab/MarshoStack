import re

from schemas import FirstScopedTurn, LearnerProfile, PlanOnlyTurn, ProbeTurn, ScopeReview, ScopedAssessmentTurn, ScopedTurn
from services.llm import ProviderError, Tutor


def words(text: str) -> str:
    return " ".join(re.findall(r"[\w+#]+", text.casefold()))


async def extract(tutor: Tutor, state: dict) -> dict:
    declarations = [state["goal"], *(item["ответ"] for item in state["clarifications"])]
    saved = state.get("learner_profile")
    if saved is not None and state.get("profile_version") == len(declarations):
        return saved
    parts = [part.strip() for declaration in declarations
             for part in re.split(r"(?<=[.!?;])\s+|\n+", declaration, maxsplit=30) if part.strip()]
    sources = {f"s{i}": text for i, text in enumerate(parts, 1)}
    profile = await tutor.generate(
        "probe", "Только классифицируй собственные высказывания ученика, не задавай вопросов. "
        "claimed — то, что ученик прямо сказал, что уже знает или умеет, с заявленным уровнем и предметом; "
        "это пока не подтверждено. difficulties — то, что пробовал, но даётся трудно; unfamiliar — то, "
        "чего не знает или ещё не начинал; goals — то, чего хочет достичь. Одно желание не даёт claimed. "
        "В topic используй название навыка с необходимым контекстом, а в source_id — ключ фрагмента, "
        "подтверждающего этот статус. Разбей перечисленные навыки по одному, "
        "сохраняй уровни. Если ученик поправил предыдущее заявление, учитывай последнее. "
        "При отсутствии данных оставь список пустым.",
        LearnerProfile, {"фрагменты ученика": sources},
    )
    try:
        saved = {group: [{"topic": item.topic, "quote": sources[item.source_id]} for item in claims]
                 for group, claims in profile}
    except KeyError as error:
        raise ProviderError("Не удалось привязать исходные знания к словам ученика. Попробуйте ещё раз.") from error
    state["learner_profile"] = saved
    state["profile_version"] = len(declarations)
    return saved


def scopes(profile: dict, state: dict) -> dict[str, str]:
    excluded = {words(item["topic"]) for item in profile["unfamiliar"]}
    selected = {}
    ids = state.setdefault("scope_ids", {})
    for item in profile["claimed"]:
        name = words(item["topic"])
        if name and name not in excluded:
            key = ids.setdefault(name, f"k{len(ids) + 1}")
            selected[key] = item["topic"]
    return selected


def mentions_future(result: ScopedTurn, profile: dict) -> bool:
    known = {words(item["topic"]) for item in profile["claimed"]}
    blocked = {words(item["topic"]) for item in profile["unfamiliar"]}
    blocked.update(words(item["topic"]) for item in profile["goals"] if words(item["topic"]) not in known)
    known_words = " ".join(known).split()
    blocked.update(word for topic in tuple(blocked) for word in topic.split()
                   if re.fullmatch(r"[a-z]+\d+", word) and word not in known_words)
    text = " " + words(" ".join([result.text, result.question.prompt, result.question.reference,
                                 *result.question.options])) + " "
    return any(term and f" {term} " in text for term in blocked)


async def review_card(tutor: Tutor, result: ScopedTurn, topic: str, profile: dict, missed: list) -> ScopeReview:
    return await tutor.generate(
        "probe", "Проверь диагностическую карточку перед показом, ничего не генерируй. Верни allowed=true "
        "только если навык действительно заявлен в цитате как уже известный, а для решения достаточно "
        "этого навыка на заявленном уровне и информации из условия. Если вопрос хотя бы неявно требует "
        "незнакомой темы или будущего уровня, либо повторяет уже проверенное непонимание другими словами, "
        "верни allowed=false. Новая ситуация допустима, новые обязательные предпосылки — нет. "
        "Если указан уровень, типичное для него применение допустимо без отдельного перечисления поднавыков. "
        "Отдельно оцени measures_skill: true только если сам ответ показывает применение навыка, "
        "предсказание результата или объяснение. Вопрос о том, что ученик хочет, предпочитает или считает, "
        "что умеет, не проверяет навык, даже если его варианты упоминают правильные темы. "
        "Для choice оцени, что ровно один вариант верен по условию, а не по вкусу или самооценке ученика.",
        ScopeReview, {"выбранный навык": topic, "профиль ученика": profile,
                      "карточка": result.question.model_dump(), "вводный текст": result.text,
                      "проверенные границы": missed},
    )


async def next_turn(tutor: Tutor, state: dict, profile: dict, catalogue: dict[str, str],
                    attempt: dict | None, route_instruction: str, plan_context: dict) -> ProbeTurn:
    observations = state["observations"]
    prev = [item for item in observations if item.get("scope_id") in catalogue]
    if attempt is not None and attempt.get("навык") not in catalogue:
        attempt = None  # The old card was issued without a valid declared scope.
    missed = {item["scope_id"] for item in prev if item["outcome"] != "correct"}
    allowed = {key: topic for key, topic in catalogue.items() if key not in missed}

    async def plan() -> ProbeTurn:
        return await tutor.generate(
            "probe", "Построй путь от подтверждённых навыков к цели. Самооценка не доказательство; "
            "ошибки и «Не знаю» отмечают место старта. Незнакомые темы включай в будущее обучение, не в проверку. "
            + route_instruction, PlanOnlyTurn, plan_context | {"наблюдения": [
                item | {"навык": catalogue[item["scope_id"]]} for item in prev[-12:]
            ]},
        )

    if attempt is None and (not allowed or len(prev) >= 2 and
                            all(item["answer"] == "Не знаю" for item in prev[-2:])):
        return await plan()
    instruction = (
        "Диагностируй только перечисленные навыки и только в пределах заявленного уровня. "
        "Первый вопрос требует рассуждения или применения существующего навыка, не знания новой технологии. "
        "Укажи его точный scope_id из списка. По ошибке выбирай более простую опору; "
        "не возвращайся к навыку, который ученик не продемонстрировал. Если после проверки данных достаточно, "
        "выбери ready без вопроса и без scope_id. До первой попытки нужен probe. "
        "Дай конкретную ситуацию с заданными данными и попроси применить навык или объяснить ход мысли. "
        "Не спрашивай о предпочтении, цели или самооценке. В choice правильный вариант первым, всего три, "
        "только один вариант верен по условию; в open options пуст, reference — эталон. "
        "Вопрос должен быть понятен без незнакомых инструментов и терминов; не раскрывай эталон."
    )
    context = {
        "доступные навыки": [{"id": key, "тема": topic} for key, topic in allowed.items()],
        # Scores and checked scopes influence the next question without reintroducing the target text.
        "результаты проверок": [{"навык": item["scope_id"], "результат": item["outcome"]} for item in prev[-8:]],
    }
    if attempt is not None:
        result = await tutor.generate(
            "probe", "Оцени ответ по эталону в diagnostic_assessment. При ошибке не выбирай тот же навык. "
            + instruction, ScopedAssessmentTurn, context | {"оцениваемый ответ": attempt},
        )
        key = attempt["навык"]
        record = {"question": attempt["вопрос"], "answer": attempt["ответ"],
                  "outcome": result.diagnostic_assessment.outcome, "kind": "open", "scope_id": key}
        observations.append(record)
        prev.append(record)
        if record["outcome"] != "correct":
            allowed.pop(key, None)
            if not allowed or result.scope_id == key:
                return await plan()
    else:
        first = not prev
        result = await tutor.generate(
            "probe", ("Это первая проверка: составь одну карточку; обязательно заполни scope_id и question. "
                      if first else "") + instruction,
            FirstScopedTurn if first else ScopedTurn, context,
        )
    boundaries = [{"вопрос": item["question"], "результат": item["outcome"]}
                  for item in prev if item["outcome"] != "correct"][-8:]
    for candidate in range(2):
        if result.kind != "probe" or result.scope_id not in allowed or mentions_future(result, profile):
            break
        review = await review_card(tutor, result, allowed[result.scope_id], profile, boundaries)
        if review.allowed and review.measures_skill:
            return ProbeTurn(kind="probe", text=result.text, question=result.question, scope_id=result.scope_id)
        if prev or candidate:
            break
        issue = ("Карточка вышла за пределы заявленного навыка. Проверь один простой элемент навыка "
                 "в его собственном контексте, без соседних тем или инструментов. " if not review.allowed else
                 "Карточка проверяла самооценку, а не умение. Дай небольшую задачу с условием "
                 "и проверяемым ответом; не задавай вопрос о намерениях. ")
        result = await tutor.generate(
            "probe", issue + instruction, FirstScopedTurn, context,
        )
    if prev:
        return await plan()
    raise ProviderError("Модель не предложила проверяемую задачу в пределах заявленных знаний. Попробуйте ещё раз.")
