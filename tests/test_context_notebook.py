import re
import unittest

from services.course_content import COURSES
from services.courses import delivered_topics
from services.notes import notebook_markdown


def topic(key="t1", **fields):
    return {"id": key, "title": "Раздел " + key, "summary": "Описание", "requires": [],
            "material": None, **fields}


def lesson(body, title="Переменные"):
    return {"title": "Личная цель из анкеты…", "goal": "Личная цель из анкеты ученика",
            "topics": [topic(title=title, notebook=body, note_tasks=[])],
            "transcript": [{"role": "learner", "kind": "message", "text": "Личный ответ"}]}


class NotebookExportTests(unittest.TestCase):
    def test_course_blocks_export_with_or_without_topics_and_do_not_repeat_topic_blocks(self):
        general = {"id": "b1", "topic_id": None, "title": "Общий вопрос", "body": "Вводное пояснение",
                   "prompt": "Что следует дальше?", "feedback": "Порядок указан верно", "reference": "Закрытый ключ"}
        specific = {"id": "b2", "topic_id": "t1", "title": "Пример главы", "body": "Материал главы"}
        for with_topic in (False, True):
            with self.subTest(with_topic=with_topic):
                data = lesson("Основной материал")
                data["learning_blocks"] = [general]
                if with_topic:
                    data["topics"][0]["blocks"] = [specific]
                    data["learning_blocks"].append(specific)
                else:
                    data["topics"] = []
                result = notebook_markdown(data)
                for field in ("title", "body", "prompt", "feedback"):
                    self.assertIn(general[field], result)
                self.assertEqual(result.count(specific["body"]), int(with_topic))
                for private in (general["reference"], data["goal"], "Личный ответ"):
                    self.assertNotIn(private, result)

    def test_each_authored_chapter_exports_with_its_paragraphs_tables_and_code_intact(self):
        for course in COURSES.values():
            for level in course["levels"]:
                with self.subTest(title=level["title"]):
                    body = level["lesson"]
                    result = notebook_markdown(lesson(body, level["title"]))
                    # The exporter may pad literal examples with blank lines.
                    normalized = re.sub(r"\n{3,}", "\n\n", result)
                    self.assertTrue(body in normalized, "Chapter Markdown changed during export")
                    self.assertEqual(result.count("```"), body.count("```"))

    def test_export_uses_no_intake_or_chat_metadata(self):
        result = notebook_markdown(lesson("Прочитанный урок"))
        self.assertNotIn("Личная цель", result)
        self.assertNotIn("Личный ответ", result)
        self.assertIn("Прочитанный урок", result)

    def test_literal_example_keeps_layout_and_uses_its_own_delimiters(self):
        code = 'if ready:\n    print("````")\n\n    finish()'
        result = notebook_markdown(lesson("### Пример\n\n~~~python\n" + code + "\n~~~"))
        self.assertIn("### Пример", result)
        match = re.search(r"^(`{5,})(?:python)?\n" + re.escape(code) + r"\n\1$", result, re.M)
        self.assertIsNotNone(match, result)

    def test_only_exporter_selects_code_block_format(self):
        result = notebook_markdown(lesson("```diagram\nA -> B"))
        self.assertNotIn("```diagram", result)
        self.assertRegex(result, r"(?m)^```\nA -> B\n```$")

    def test_curated_inline_code_and_table_stay_in_their_paragraphs(self):
        body = "### Сравнение\n\nПроверка `a < b` возвращает значение.\n\n| Выражение | Перевод |\n|---|---|\n| голоден / голодна | *tengo hambre* |"
        self.assertIn(body, notebook_markdown(lesson(body)))

    def test_links_and_markup_are_literal_in_titles_theory_and_tasks(self):
        # Local documentation fragments; the exporter only returns a string.
        data = lesson("![Эскиз](sketch.svg)\n<small>Размер</small>", title="[Тема](#intro)")
        data["topics"][0]["note_tasks"] = [{"context": "[Схема](#map)", "prompt": "Читайте README.md"}]
        result = notebook_markdown(data)
        self.assertIn("`[Тема](#intro)`", result)
        for value in ("![Эскиз](sketch.svg)", "<small>Размер</small>", "[Схема](#map)"):
            self.assertIn("```\n" + value + "\n```", result)


class DeliveredTheoryTests(unittest.TestCase):
    def test_active_guided_card_is_delivered_even_without_history(self):
        for version in (1, 2):
            with self.subTest(version=version):
                state = {"engine_version": version, "topics": [topic()], "current": "t1",
                         "card": {"topic_id": "t1", "kind": "study", "mode": "guided", "theory": "На экране"}}
                self.assertEqual(list(delivered_topics(state))[0]["notebook"], "На экране")
                state["card"]["mode"] = "discovery"
                self.assertIsNone(list(delivered_topics(state))[0]["notebook"])

    def test_accumulates_only_shown_theory_once_per_topic(self):
        learning = {"guided_theory": "Основы", "material": ["Разбор"]}
        state = {"topics": [topic(learning=learning), topic("t2")], "current": "t1",
                 "pending_check": {"theory": "Ещё не показано"},
                 "card": {"kind": "study", "topic_id": "t1", "mode": "guided", "theory": "Сейчас"},
                 "transcript": [
                     {"kind": "message", "role": "tutor", "channel": "lesson", "title": "Раздел t1", "text": "Основы"},
                     {"kind": "card", "card": {"id": "a", "kind": "study", "mode": "guided",
                                               "topic_id": "t1", "theory": "Предыдущий пример"}},
                     {"kind": "message", "role": "tutor", "title": "Как это работает", "text": "Старый разбор"},
                     {"kind": "card", "card": {"id": "b", "kind": "study", "mode": "discovery",
                                               "topic_id": "t2", "theory": "Скрытый ответ"}},
                     {"kind": "message", "role": "learner", "text": "Личное"},
                 ]}
        for mastered in (False, True):
            with self.subTest(mastered=mastered):
                if mastered:
                    state["topics"][0]["material"] = {"theory": "Основы\n\nРазбор"}
                first, second = delivered_topics(state)
                self.assertCountEqual(first["notebook"].split("\n\n"),
                                      ["Основы", "Разбор", "Предыдущий пример", "Старый разбор", "Сейчас"])
                self.assertIsNone(second["notebook"])
