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


# A small passive subset preserves ordinary headings, lists, emphasis and tables.
# Everything else is exported literally instead of guessing at a renderer's link syntax.
_PASSIVE = re.compile(r"""(?:#{1,6} )?[\w \t,;:!?'"’«»“”().…–—*|+=`-]*""")
_OPEN_FENCE = re.compile(r"[ \t]*(`{3,}|~{3,})(.*)")
_HIGHLIGHT = {"python", "javascript", "typescript", "sql", "json", "text"}


def _passive_line(line):
    # A spaced slash and comparison signs in simple inline examples are literal.
    if "``" in line or line.count("`") % 2 or re.search(r"\.(?=\w)", line):
        return False
    parts = line.replace(" / ", " ").split("`")
    for i in range(1, len(parts), 2):
        if "|" not in line and re.fullmatch(r"[\w \t<>=+-]+", parts[i]):
            parts[i] = "example"
    return bool(_PASSIVE.fullmatch("`".join(parts)))


def _delimiter(text, minimum):
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(minimum, longest + 1)


def _literal_block(lines, language=""):
    fence = _delimiter("\n".join(lines), 3)
    return ["", fence + (language if language in _HIGHLIGHT else ""), *lines, fence, ""]


def _notebook_body(text):
    output = []
    lines = iter(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"))
    for line in lines:
        opening = _OPEN_FENCE.fullmatch(line)
        if opening:
            marker, language = opening.groups()
            code = []
            for content in lines:
                token = content.strip(" \t")
                if len(token) >= len(marker) and token.strip(marker[0]) == "":
                    break
                code.append(content)
            output.extend(_literal_block(code, language.strip()))
        elif _passive_line(line):
            output.append(line)
        else:
            output.extend(_literal_block([line]))
    return "\n".join(output)


def _notebook_title(text):
    line = " ".join(text.split())
    if _passive_line(line):
        return line
    fence = _delimiter(line, 1)
    pad = " " if "`" in line else ""
    return fence + pad + line + pad + fence


def notebook_markdown(lesson: dict) -> str:
    chapters = [topic for topic in lesson["topics"] if topic["notebook"] or topic["note_tasks"]]
    lines = ["# Учебный конспект", "", "## Оглавление", ""]
    lines.extend(f"{i}. {_notebook_title(t['title'])}" for i, t in enumerate(chapters, 1))
    for i, topic in enumerate(chapters, 1):
        lines += ["", f"## {i}. " + _notebook_title(topic["title"]), "", _notebook_body(topic["notebook"] or topic["summary"])]
        if topic["note_tasks"]:
            lines += ["", "### Самостоятельная практика", ""]
            for task in topic["note_tasks"]:
                if task.get("context"):
                    lines.append(_notebook_body(task["context"]))
                lines += [_notebook_body(task["prompt"]), ""]
    return "\n".join(lines)
