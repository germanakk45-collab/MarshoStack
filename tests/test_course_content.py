import unittest


class CourseContentTests(unittest.TestCase):
    def setUp(self):
        from services.course_content import COURSES, exact_grade

        self.courses = COURSES
        self.grade = exact_grade

    def test_routes_can_be_rendered_and_practised_offline(self):
        self.assertEqual(set(self.courses), {"python", "english", "spanish"})
        seen = set()
        for route, course in self.courses.items():
            with self.subTest(route=route):
                for key in ("title", "description", "module"):
                    self.assertTrue(course[key].strip())
                self.assertEqual(len(course["levels"]), 2)
                for level in course["levels"]:
                    for key in ("title", "summary", "theory"):
                        self.assertTrue(level[key].strip())
                    self.assertGreaterEqual(len(level["practice"]), 2)
                    for task in [level, *level["practice"]]:
                        self.assertTrue(task["context"].strip())
                        prompt = task["prompt"].strip().casefold()
                        self.assertTrue(prompt)
                        self.assertNotIn(prompt, seen)
                        seen.add(prompt)
                        self.assertTrue(task["hints"])
                        self.assertTrue(all(h.strip() for h in task["hints"]))
                        self.assertTrue(self.grade(task["reference"], task["answers"]))
                        self.assertFalse(self.grade("", task["answers"]))

    def test_spanish_capstone_requires_interpretation_into_russian(self):
        level = self.courses["spanish"]["levels"][-1]
        source = "Quiero una pizza grande porque tengo hambre hoy."
        self.assertIn(source, level["context"] + level["prompt"])
        self.assertFalse(self.grade(source, level["answers"]))
        for translation in (
            "Я хочу большую пиццу, потому что сегодня я голоден.",
            "Я хочу большую пиццу, потому что сегодня я голодна.",
            "Сегодня я голодна, поэтому хочу большую пиццу.",
            "Сегодня я голоден, поэтому хочу большую пиццу.",
        ):
            self.assertTrue(self.grade(translation, level["answers"]), translation)
        for answer in level["answers"]:
            self.assertNotIn(answer.casefold(), level["context"].casefold())
        self.assertFalse(self.grade("Я хочу маленькую пиццу, потому что сегодня я голоден.", level["answers"]))
        self.assertEqual(len(level["hints"]), 3)
        for term, hint in zip(("grande", "tengo hambre", "una"), level["hints"]):
            self.assertIn(term, hint.casefold())

    def test_first_discoveries_model_the_form_before_asking_for_an_answer(self):
        examples = {"python": r"\b(\w+)\s*=\s*\1\s*\+\s*\d+", "english": r"Can we meet on \w+ at \w+\?"}
        for route, example in examples.items():
            with self.subTest(route=route):
                task = self.courses[route]["levels"][0]
                self.assertRegex(task["context"], example)
                self.assertNotIn(task["reference"], task["context"])

    def test_prose_ignores_presentation_but_requires_an_entire_listed_answer(self):
        accepted = ["Can I pay by card?", "Could I pay by card, please?"]
        self.assertTrue(self.grade("  COULD I  pay by card please! ", accepted))
        self.assertTrue(self.grade("ещё, пожалуйста.", ["Еще пожалуйста"]))
        self.assertFalse(self.grade("pay by card", accepted))
        self.assertFalse(self.grade("Can I not pay by card?", accepted))
        self.assertFalse(self.grade("si", ["sí"]))
        self.assertFalse(self.grade("Can we meet at .5?", ["Can we meet at 5?"]))
        self.assertFalse(self.grade("...", [""]))

    def test_symbols_and_code_have_meaning(self):
        for wrong, right in [
            ("3", "-3"), ("15", "1.5"), ("2 3", "2+3"), ("2+3", "2-3"),
            ("score > 2", "score >= 2"), ("X = 1", "x = 1"),
            ("print('a b')", "print('a  b')"), ("ab", "a.b"),
            ("a b", "a,b"), ("NOT ready", "not ready"), ("X", "x"),
            ("if x:\n    a()\n    b()", "if x:\n    a()\nb()"),
        ]:
            with self.subTest(wrong=wrong, right=right):
                self.assertFalse(self.grade(wrong, [right]))
        self.assertTrue(self.grade("score>=2", ["score >= 2"]))
