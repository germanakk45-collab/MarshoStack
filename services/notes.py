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
