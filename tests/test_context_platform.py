import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import create_app


class NoTutor:
    available = False

    async def generate(self, *args):
        raise AssertionError("Prepared course called a model")


class ContextPlatform(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "courses.db"
        self.client = TestClient(create_app(self.db, NoTutor()), base_url="http://localhost")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def start(self, entry="beginner", mode="discovery", **extra):
        r = self.client.post("/api/lessons", json={"source": "live", "goal": "Испанский в поездке",
                             "course_id": "spanish", "course_entry": entry, "mode": mode, **extra})
        self.assertEqual(r.status_code, 201, r.text)
        self.state = r.json()
        self.path = "/api/lessons/" + self.state["id"]

    def action(self, kind, **kwargs):
        card = self.state["card"]
        r = self.client.post(self.path + "/actions", json={"kind":kind, "revision":self.state["revision"],
            "request_id":str(uuid4()), "item_id":card["id"] if card else None, **kwargs})
        self.assertEqual(r.status_code, 200, r.text)
        self.state = r.json()

    def test_public_catalog_contains_no_answers_or_hidden_hints(self):
        r = self.client.get("/api/courses")
        self.assertEqual(r.status_code, 200)
        self.assertEqual({item["id"] for item in r.json()}, {"python","english","spanish"})
        for item in r.json():
            self.assertGreaterEqual(len(item["levels"]), 2)
            self.assertEqual(set(item["levels"][0]), {"title", "summary"})

    def test_experienced_ready_course_goes_to_existing_diagnostic_not_fixed_plan(self):
        self.start("experienced")
        self.assertEqual(self.state["phase"], "intro")
        self.assertFalse(self.state["topics"])
        self.assertFalse(self.state["prepared"])

    def test_reveal_and_hints_cannot_grant_mastery(self):
        self.start()
        self.assertEqual(self.state["phase"], "plan")
        self.action("next")
        self.assertEqual(self.state["card"]["origin"], "prepared")
        self.assertIsNone(self.state["card"]["revealed"])
        self.action("hint")
        self.assertEqual(len(self.state["card"]["hints"]), 1)
        self.action("reveal")
        self.assertTrue(self.state["card"]["revealed"])
        self.action("continue_revealed")
        self.assertEqual(self.state["next_step"], "practice")
        self.action("next")
        prompt = self.state["card"]["prompt"]
        self.action("reveal")
        self.action("continue_revealed")
        self.action("next")
        self.assertNotEqual(prompt, self.state["card"]["prompt"])
        self.assertEqual(self.state["topics"][0]["status"], "active")
        self.assertEqual(self.client.get(self.path).json(), self.state)

    def test_provided_theory_exports_before_mastery_and_survives_reload(self):
        self.start(mode="guided")
        self.action("next")
        self.assertTrue(self.state["current_theory"])
        self.assertEqual(self.state["topics"][0]["notebook"], self.state["current_theory"])
        r = self.client.get(self.path + "/notebook.md")
        self.assertEqual(r.status_code, 200)
        self.assertIn("##", r.text)
        self.assertEqual(self.state["topics"][1]["notebook"], None)
        self.action("next")
        self.assertEqual(self.state["card"]["kind"], "study")

    def test_independent_practice_advances_only_after_correct_answer(self):
        self.start()
        from services.course_content import COURSES
        level = COURSES["spanish"]["levels"][0]
        self.action("next")
        self.action("answer", answer="совершенно другой смысл")
        self.assertEqual(self.state["topics"][0]["status"], "active")
        self.action("answer", answer=level["answers"][0])
        self.assertEqual(self.state["next_step"], "practice")
        self.action("next")
        self.action("answer", answer=level["practice"][0]["answers"][0])
        self.assertEqual(self.state["topics"][0]["status"], "mastered")
        self.assertEqual(self.state["topics"][1]["status"], "active")
        self.assertTrue(self.state["topics"][0]["note_tasks"])
        self.assertIn(level["practice"][0]["prompt"], self.client.get(self.path+"/notebook.md").text)

    def test_textbook_has_distinct_check_application_and_independent_practice(self):
        self.start(mode="guided", textbook=True)
        from services.course_content import COURSES
        level = COURSES["spanish"]["levels"][0]
        self.action("next")
        chapter = self.state["current_theory"]
        self.assertEqual(chapter, level["lesson"])
        self.assertIsNone(self.state["card"])
        self.action("next")
        self.assertEqual(self.state["card"]["stage"], "check")
        self.assertNotEqual(self.state["card"]["prompt"], level["prompt"])
        self.action("answer", answer=level["check"]["answers"][0])
        self.assertEqual(self.state["next_step"], "context")
        self.action("next")
        self.assertEqual(self.state["card"]["stage"], "context")
        self.action("hint")
        self.action("answer", answer=level["answers"][0])
        self.assertEqual(self.state["topics"][0]["status"], "active")
        self.action("next")
        self.assertEqual(self.state["card"]["stage"], "practice")
        self.action("answer", answer=level["practice"][0]["answers"][0])
        self.assertEqual(self.state["topics"][0]["status"], "mastered")
        self.assertIn(chapter, self.state["topics"][0]["notebook"])
        self.assertIn(level["prompt"], self.client.get(self.path + "/notebook.md").text)

    def test_discovery_task_resumes_with_hints_after_visiting_guided(self):
        self.start(textbook=True)
        self.action("next")
        self.assertIsNone(self.state["current_theory"])
        self.action("hint")
        previous = self.state["card"]
        self.action("set_mode", mode="guided")
        self.assertIsNone(self.state["card"])
        self.assertTrue(self.state["current_theory"])
        self.action("set_mode", mode="discovery")
        self.assertEqual(self.state["card"], previous)

    def test_asking_about_next_chapter_does_not_invalidate_independent_solution(self):
        self.start(textbook=True)
        self.action("next")
        self.action("answer", answer="Una pizza grande, por favor.")
        self.action("next")
        self.action("ask", educational=True, answer="Перейдём к следующей главе.")
        self.assertEqual(self.state["learning_blocks"][-1]["kind"], "route")
        self.action("answer", answer="Una ensalada pequeña, por favor.")
        self.assertEqual(self.state["topics"][0]["status"], "mastered")

    def test_switch_modes_before_opening_new_chapter(self):
        self.start(textbook=True)
        self.action("next")
        self.action("answer", answer="Una pizza grande, por favor.")
        self.action("next")
        self.action("answer", answer="Una ensalada pequeña, por favor.")
        self.action("set_mode", mode="guided")
        self.assertTrue(self.state["current_theory"])
        self.assertEqual(self.state["current"], "t2")
        self.assertEqual(self.state["topics"][0]["status"], "mastered")

    def test_retry_enrollment_signed_before_textbook_upgrade(self):
        from hashlib import sha256
        from models import Lesson
        from schemas import StartLesson
        body = {"request_id": str(uuid4()), "source": "live", "goal": "Учу английский"}
        first = self.client.post("/api/lessons", json=body)
        old_wire = StartLesson.model_validate(body).model_dump_json(exclude={"request_id", "textbook"})
        with self.client.app.state.learning.db.write() as session:
            row = session.get(Lesson, first.json()["id"])
            row.state = dict(row.state, enrolment_digest=sha256(old_wire.encode()).hexdigest())
        again = self.client.post("/api/lessons", json=body)
        self.assertEqual(again.status_code, 201)
        self.assertEqual(again.json()["id"], first.json()["id"])
        self.assertEqual(self.client.post("/api/lessons", json=body | {"textbook":True}).status_code, 409)

    def test_guided_switch_saves_theory_and_discovery_unknown_exhausts_authored_hints(self):
        self.start()
        self.action("next")
        for _ in range(self.state["card"]["hint_limit"]):
            self.action("unknown")
        self.action("set_mode", mode="guided")
        self.assertEqual(self.state["topics"][0]["notebook"], self.state["card"]["theory"])

    def test_extension_preserves_mastered_chapters_and_uses_live_generation(self):
        from services.course_content import COURSES
        self.start()
        for level in COURSES["spanish"]["levels"]:
            self.action("next")
            self.action("answer", answer=level["answers"][0])
            self.action("next")
            self.action("answer", answer=level["practice"][0]["answers"][0])
        self.assertEqual(self.state["phase"], "complete")
        before = self.state["topics"]

        class RouteTutor:
            available = True
            async def generate(self, role, instruction, schema, context):
                return schema(kind="plan", text="Теперь уточним заказ.", topics=[
                    {"title":"Уточнить состав", "summary":"Задать вопрос официанту.", "requires":[]}
                ])
        self.client.app.state.learning.tutor = RouteTutor()
        self.action("extend_course")
        self.assertEqual(self.state["topics"][:2], before)
        self.assertEqual(self.state["current"], "t3")
        self.assertEqual(self.state["topics"][2]["requires"], ["t2"])

    def test_unknown_after_final_hint_retires_disclosed_practice(self):
        self.start()
        self.action("next")
        self.action("answer", answer="Una pizza grande, por favor.")
        self.action("next")
        for _ in range(self.state["card"]["hint_limit"] + 1):
            self.action("unknown")
        self.assertIsNone(self.state["card"])
        self.action("next")
        self.action("reveal")
        self.action("continue_revealed")
        response = self.client.post(self.path + "/actions", json={
            "kind": "next", "revision": self.state["revision"], "request_id": str(uuid4())})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.client.get(self.path).json()["topics"][0]["status"], "active")

    def test_enrollment_retry_returns_same_lesson_and_rejects_repurposed_id(self):
        body = {"request_id": str(uuid4()), "source": "live", "goal": "English",
                "course_id": "english", "course_entry": "beginner"}
        first = self.client.post("/api/lessons", json=body)
        self.assertEqual(first.status_code, 201)
        again = self.client.post("/api/lessons", json=body)
        self.assertEqual(again.json()["id"], first.json()["id"])
        self.assertEqual(len(self.client.get("/api/lessons").json()), 1)
        self.assertEqual(self.client.post("/api/lessons", json=body | {"goal":"Python"}).status_code, 409)

    def master_first(self):
        self.start()
        self.action("next")
        self.action("answer", answer="Una pizza grande, por favor.")
        self.action("next")
        self.action("answer", answer="Una ensalada pequeña, por favor.")

    def test_extra_practice_from_mastered_chapter_works_without_provider(self):
        self.master_first()
        self.action("practice", topic_id="t1")
        self.assertEqual(self.state["card"]["origin"], "prepared")
        self.action("reveal")
        self.action("continue_revealed")
        self.assertEqual(self.state["current"], "t2")
        self.assertIsNone(self.state["card"])
        self.action("practice", topic_id="t1")
        for _ in range(self.state["card"]["hint_limit"] + 1):
            self.action("unknown")
        self.assertTrue(self.state["feedback"]["text"])

    def test_due_review_accepts_authored_answer_without_provider(self):
        self.master_first()
        with patch("services.review.available", return_value=True):
            self.action("review_start", topic_id="t1")
            self.action("review_answer", answer="Una ensalada pequeña, por favor.",
                        item_id=self.state["review"]["card"]["id"])
        self.assertEqual(self.state["review"]["feedback"]["tone"], "success")
