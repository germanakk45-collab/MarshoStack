from copy import deepcopy

from schemas import Action

MODE_NAMES = {"guided": "Guided Learning", "discovery": "Discovery"}


def visible_card(card: dict | None) -> dict | None:
    if not card:
        return None
    question = card["question"]
    return {
        "id": card["id"], "kind": card["kind"], "answer_kind": question["kind"],
        "prompt": question["prompt"], "options": question["options"], "mode": card.get("mode"),
        "hints": card["hints"], "topic_id": card.get("topic_id"), "context": card.get("context"),
        "theory": card.get("theory") if card.get("mode") == "guided" else None,
        "origin": card.get("origin"), "hint_limit":len(card.get("hint_bank", [1,2,3])),
        "stage": card.get("stage"),
        "revealed": card.get("revealed"),
    }


def post(log: list, text: str, role="tutor", **fields) -> None:
    log.append({"kind": "message", "role": role, "text": text, **fields})


def card_entry(log: list, card: dict) -> None:
    public = deepcopy(visible_card(card))
    # Подсказки записываются отдельно в хронологическом порядке.
    public.pop("hints")
    log.append({"kind": "card", "card": public})


def plan_entry(log: list, state: dict) -> None:
    log.append({"kind": "plan", "assessment": state["assessment"],
                "topics": [{"title": t["title"], "summary": t["summary"]} for t in state["topics"]]})


def feedback_entry(log: list, feedback: dict) -> None:
    post(log, feedback["text"], title=feedback["title"], tone=feedback["tone"])
    if feedback.get("theory"):
        post(log, feedback["theory"], title="Как это работает")


def history(s: dict) -> list:
    if "transcript" in s:
        return s["transcript"]
    log = []
    post(log, s["goal"], "learner")
    if s["phase"] == "intro":
        return log
    post(log, "Начинаем с авторского стартового маршрута." if s.get("prepared") else
         "Офлайн-пример о дробях. Здесь используются готовые задания, а не модель."
         if s["source"] == "demo" else "Начнём с двух коротких вопросов, чтобы подобрать маршрут под вашу цель.")
    for observation in s["observations"]:
        post(log, observation["question"], title="Диагностика")
        post(log, observation["answer"], "learner")
    if s["topics"]:
        plan_entry(log, s)
    if s["phase"] == "complete":
        post(log, "Вы прошли все темы маршрута. Можно закрепить материал на практике.", title="Маршрут пройден")
    for key in ("feedback", "review_feedback"):
        if s.get(key):
            feedback_entry(log, s[key])
    for key in ("card", "review_card"):
        if s.get(key):
            card_entry(log, s[key])
            for i, hint in enumerate(s[key]["hints"], 1):
                post(log, hint, title=f"Подсказка {i} из 3")
    if battle := s.get("battle"):
        for message in battle["messages"]:
            post(log, message["text"], message["role"], channel="battle")
        if battle.get("summary"):
            post(log, battle["summary"], title="Итог дискуссии", channel="battle")
    return log


def snapshot(s: dict) -> dict:
    keys = ("card", "review_card", "feedback", "review_feedback", "mode", "phase")
    return {key: deepcopy(s.get(key)) for key in keys}


def record(s: dict, before: dict, action: Action) -> None:
    log = s["transcript"]
    kind = action.kind
    if kind in {"answer", "unknown", "review_answer", "review_unknown"}:
        card = before["review_card" if kind.startswith("review") else "card"]
        if kind.endswith("unknown"):
            text = "Не знаю"
        elif card["question"]["kind"] == "choice":
            text = next(o["text"] for o in card["question"]["options"] if o["id"] == action.option_id)
        else:
            text = action.answer
        post(log, text, "learner")
    elif kind in {"ask", "block_answer"}:
        post(log, action.answer, "learner", channel="mentor")
        if reply := s.pop("_reply", None):
            post(log, reply, channel="mentor")
    elif kind == "clarify":
        post(log, action.answer, "learner")
    if probe_text := s.pop("_probe_text", None):
        post(log, probe_text)
    if kind == "set_mode":
        post(log, "/discovery" if action.mode == "discovery" else "/learn", "learner")
        if s["phase"] in {"intro", "clarify", "diagnosis"}:
            post(log, f"После диагностики продолжим в режиме {MODE_NAMES[s['mode']]}.")
        elif s["mode"] == before["mode"]:
            post(log, f"Режим {MODE_NAMES[s['mode']]} уже выбран.")
        elif s["phase"] == "complete":
            post(log, f"Выбран режим {MODE_NAMES[s['mode']]}. Прогресс сохранён, можно открыть практику.")
    if s["mode"] != before["mode"] and s["phase"] not in {"intro", "clarify", "diagnosis"}:
        post(log, f"Режим обучения: {MODE_NAMES[s['mode']]}.")
    for key in ("feedback", "review_feedback"):
        if s.get(key) and (s[key] != before[key] or kind in {"answer", "unknown", "review_answer", "review_unknown"}
                           and key == ("review_feedback" if kind.startswith("review") else "feedback")):
            feedback_entry(log, s[key])
    if s["phase"] == "plan" and before["phase"] != "plan":
        plan_entry(log, s)
    if theory := s.pop("_theory", None):
        post(log, theory["text"], title=theory["title"], channel="lesson")
    if s["phase"] == "complete" and before["phase"] != "complete":
        post(log, "Вы прошли все темы маршрута. Закрепите материал на практике или сохраните конспект.",
             title="Маршрут пройден")
    for key in ("card", "review_card"):
        old, new = before[key], s.get(key)
        if not new:
            continue
        if not old or new["id"] != old["id"] or new.get("mode") != old.get("mode"):
            card_entry(log, new)
        elif len(new["hints"]) > len(old["hints"]):
            post(log, new["hints"][-1], title=f"Подсказка {len(new['hints'])} из 3")
    if kind == "battle_start":
        post(log, s["battle"]["messages"][0]["text"], title="Knowledge Battle", channel="battle")
    elif kind == "battle_reply":
        for msg in s["battle"]["messages"][-2:]:
            post(log, msg["text"], msg["role"], channel="battle")
    elif kind == "battle_finish":
        post(log, s["battle"]["summary"], title="Итог дискуссии", channel="battle")
