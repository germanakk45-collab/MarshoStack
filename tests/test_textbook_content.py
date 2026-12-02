import re
import subprocess
import sys
import unittest

from services.course_content import COURSES, exact_grade


class TextbookContentTests(unittest.TestCase):
    def test_chapters_teach_without_repeating_exercise_solutions(self):
        for route, course in COURSES.items():
            for level in course["levels"]:
                with self.subTest(route=route, title=level["title"]):
                    self.assertIn("lesson", level)
                    lesson = level["lesson"]
                    self.assertRegex(lesson, r"^# .+")
                    self.assertRegex(lesson, r"(?m)^## .+")
                    if route != "python":
                        self.assertRegex(lesson, r"(?m)^\|.*\n\|[- :|]+\|$")
                    for task in [level, *level["practice"]]:
                        for answer in task["answers"]:
                            self.assertNotIn(answer.casefold(), lesson.casefold())

    def test_concept_checks_are_gradable_separately_from_all_exercises(self):
        for course in COURSES.values():
            for level in course["levels"]:
                with self.subTest(title=level["title"]):
                    self.assertIn("check", level)
                    check = level["check"]
                    self.assertTrue(check["prompt"].strip())
                    self.assertIsInstance(check["answers"], list)
                    self.assertIn(check["reference"], check["answers"])
                    self.assertTrue(exact_grade(check["reference"], check["answers"]))
                    self.assertIsInstance(check["hints"], list)
                    self.assertTrue(check["hints"] and all(h.strip() for h in check["hints"]))
                    for task in [level, *level["practice"]]:
                        self.assertNotEqual(check["prompt"], task["prompt"])
                        self.assertFalse(exact_grade(task["reference"], check["answers"]))

    def test_published_python_examples_produce_the_displayed_output(self):
        for level in COURSES["python"]["levels"]:
            with self.subTest(title=level["title"]):
                self.assertIn("lesson", level)
                blocks = re.findall(r"^```(\w+)\n(.*?)\n```$", level["lesson"], re.M | re.S)
                self.assertGreaterEqual(len(blocks), 4)
                self.assertEqual(len(blocks) % 2, 0)
                for (language, code), (output_type, output) in zip(blocks[::2], blocks[1::2]):
                    self.assertEqual((language, output_type), ("python", "text"))
                    # Run repository-authored examples only, never learner input.
                    run = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", "-c", code],
                        capture_output=True, encoding="utf-8", timeout=5, check=True,
                    )
                    self.assertEqual(run.stdout.splitlines(), output.splitlines())
