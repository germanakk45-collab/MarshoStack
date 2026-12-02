import re


def plain(text: str) -> str:
    # Не превращаем текст модели в активные ссылки, изображения или HTML.
    return re.sub(r"([\\`*_{}\[\]()#<>!|])", r"\\\1", text)


def markdown(lesson: dict) -> str:
    lines = ["# " + plain(lesson["goal"]), ""]
    if lesson["source"] == "demo":
        lines += ["Офлайн-пример MarshoStack: готовые демонстрационные материалы без ИИ.", ""]
    titles = {topic["id"]: topic["title"] for topic in lesson["topics"] if topic["material"]}
    for topic in lesson["topics"]:
        if not topic["material"]:
            continue
        lines += ["## " + plain(topic["title"]), "", plain(topic["summary"]), "", plain(topic["material"]), ""]
        dependencies = [plain(titles[key]) for key in topic["requires"] if key in titles]
        if dependencies:
            lines += ["Связанные темы: " + ", ".join(dependencies) + ".", ""]
    return "\n".join(lines)


def transcript_markdown(lesson: dict) -> str:
    lines = ["# " + plain(lesson["title"]), ""]
    for event in lesson["transcript"]:
        if event["kind"] == "message":
            label = "Вы" if event["role"] == "learner" else event.get("title") or "MarshoStack"
            lines += ["## " + plain(label), "", plain(event["text"]), ""]
        elif event["kind"] == "plan":
            lines += ["## Учебный маршрут", "", plain(event["assessment"]), ""]
            lines.extend(f"{i}. {plain(t['title'])}: {plain(t['summary'])}" for i, t in enumerate(event["topics"], 1))
            lines.append("")
        elif event["kind"] == "card":
            card = event["card"]
            lines += ["## Задание", ""]
            for key in ("context", "theory", "prompt"):
                if card[key]:
                    lines += [plain(card[key]), ""]
            lines.extend("- " + plain(option["text"]) for option in card["options"])
            lines.append("")
    return "\n".join(lines)
