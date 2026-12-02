"""Adapters for authored starter material. Mastery, revisions and storage belong to Learning."""
from copy import deepcopy

from schemas import Question, TopicPlan
from services.course_content import COURSES


def catalog():
    return [{"id": key, **{k: spec[k] for k in ("title", "description", "module")},
             "levels": [{k: level[k] for k in ("title", "summary")} for level in spec["levels"]]}
            for key, spec in COURSES.items()]


def enrol(state, key, beginner, install):
    spec = COURSES[key]
    state.update(course_id=key, course_module=spec["module"] if beginner else "Персональный маршрут",
                 title=spec["title"], prepared=beginner)
    if beginner:
        topics = [TopicPlan(title=l["title"], summary=l["summary"], requires=[i] if i else [])
                  for i, l in enumerate(spec["levels"])]
        install(state, "Стартовый модуль. Каждый уровень завершается самостоятельным испытанием.", topics)
        for topic, level in zip(state["topics"], spec["levels"]):
            topic["starter"] = deepcopy(level)


def authored_card(state, topic, learning, practice, new_card, *, reinforcement=False):
    level = topic["starter"]
    variant = level
    if practice:
        exercises = level["practice"]
        start = learning.get("practice_index", 0)
        eligible = [(i, exercises[i % len(exercises)]) for i in range(start, start + len(exercises))
                    if reinforcement or exercises[i % len(exercises)]["prompt"] not in learning.get("assisted_prompts", [])]
        if not eligible:
            return None
        index, variant = eligible[0]
        learning["practice_index"] = index + 1
    guided = not practice and state["mode"] == "guided"
    textbook = state.get("textbook") and "check" in level and "lesson" in level
    stage = "practice" if practice else learning["stage"]
    if textbook and guided and stage == "check":
        variant = level["check"]
    first = guided and not learning.get("guided_theory")
    if first:
        learning["guided_theory"] = level["lesson"] if textbook else level["theory"]
    question = Question(prompt=variant["prompt"], kind="open", options=[], reference=variant["reference"], correct_id=None)
    return new_card(question, "practice" if practice else "study", topic_id=topic["id"],
                    main_practice=practice and not reinforcement, mode="guided" if guided else "discovery", ready_for_practice=True,
                    context=variant.get("context"), origin="prepared", answers=variant["answers"],
                    hint_bank=variant["hints"], theory=None if first or practice or guided and textbook else level["theory"],
                    stage=stage if textbook and (guided or practice) else None,
                    full_lesson=learning["guided_theory"] if first else None)


def delivered_topics(state):
    """Only material already shown, independent of whether the level has been mastered."""
    exercises = {}
    history = {}
    seen = set()
    topic_by_title = {t["title"]: t["id"] for t in state["topics"]}
    last_study = None
    for event in state.get("transcript", []):
        card = event.get("card") if event["kind"] == "card" else None
        if not card:
            if event["kind"] == "message" and event.get("role") == "tutor":
                # Only typed lesson/feedback entries, never intake, mentor or learner messages.
                if event.get("channel") == "lesson":
                    key = topic_by_title.get(event.get("title"))
                elif not event.get("channel") and event.get("title") == "Как это работает":
                    key = last_study
                else:
                    continue
                if key:
                    history.setdefault(key, []).append(event["text"])
            continue
        if card["kind"] not in {"study", "practice"}:
            continue
        last_study = card.get("topic_id")
        if last_study and card.get("mode") == "guided" and card.get("theory"):
            history.setdefault(last_study, []).append(card["theory"])
        if last_study and (card["kind"] == "practice" or card.get("stage") in {"check", "context"}) and card["id"] not in seen:
            seen.add(card["id"])
            exercises.setdefault(last_study, []).append({"prompt": card["prompt"], "context": card.get("context")})

    active = state.get("card") or {}
    for t in state["topics"]:
        learning = t.get("learning", {})
        saved = list(filter(None, [learning.get("guided_theory"), *learning.get("material", [])]))
        shown = [learning.get("guided_theory"), *history.get(t["id"], ()), *saved]
        if active.get("topic_id") == t["id"] and active.get("mode") == "guided":
            shown.append(active.get("theory"))
        mastered = (t.get("material") or {}).get("theory")
        if mastered and mastered != "\n\n".join(saved):
            # A legacy snapshot can itself contain several of the recorded explanations.
            snapshot = "\n\n" + mastered + "\n\n"
            shown = [part for part in shown if part and "\n\n" + part + "\n\n" not in snapshot]
            shown.append(mastered)
        note = "\n\n".join(dict.fromkeys(filter(None, shown))) or None
        yield {"id": t["id"], "title": t["title"], "summary": t["summary"], "requires": t["requires"],
               "status": "mastered" if t["material"] else "active" if t["id"] == state["current"] else "unseen",
               "material": mastered,
               "notebook": note, "note_tasks": exercises.get(t["id"], []),
               "blocks": [b for b in public_blocks(state) if b.get("topic_id") == t["id"]]}


def public_blocks(state):
    fields = ("id", "topic_id", "kind", "title", "body", "prompt", "feedback", "resolved")
    return [{k: b[k] for k in fields if k in b} for b in state.get("learning_blocks", [])]
