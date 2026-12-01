import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from main import create_app
from schemas import BattleReply, Hint
from services.review import after_answer, available, schedule


class LearningFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "test.sqlite3"
        self.client = TestClient(create_app(self.path), base_url="http://localhost")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def start(self):
        r = self.client.post("/api/lessons", json={"source": "demo", "goal": "Дроби"})
        self.assertEqual(r.status_code, 201, r.text)
        self.state = r.json()

    def body(self, kind, **changes):
        payload = {"request_id": str(uuid4()), "revision": self.state["revision"], "kind": kind}
        if self.state["card"]:
            payload["item_id"] = self.state["card"]["id"]
        return payload | changes

    def send(self, kind, **changes):
        response = self.client.post(f"/api/lessons/{self.state['id']}/actions", json=self.body(kind, **changes))
        self.assertEqual(response.status_code, 200, response.text)
        self.state = response.json()

    def route(self):
        self.start()
        self.send("answer", option_id="b")
        self.send("answer", option_id="a")
        self.assertEqual(self.state["phase"], "plan")
        self.assertEqual(len(self.state["topics"]), 2)

    def test_complete_guided_and_discovery(self):
        self.route()
        self.send("choose_mode", mode="guided")
        self.assertTrue(self.state["card"]["theory"])
        self.assertNotIn("correct_id", self.state["card"])
        self.assertNotIn("reference", self.state["card"])
        self.send("answer", option_id="a")
        self.assertEqual(self.state["feedback"]["title"], "Разберём этот шаг")
        self.assertEqual(self.state["topics"][0]["status"], "active")
        self.send("next")
        self.send("answer", option_id="c")
        self.assertEqual(self.state["topics"][0]["status"], "mastered")

        self.send("choose_mode", mode="discovery")
        self.assertIsNone(self.state["card"]["theory"])
        self.send("hint")
        self.send("hint")
        self.assertEqual(len(self.state["card"]["hints"]), 2)
        self.send("answer", option_id="a")
        self.assertIsNotNone(self.state["card"])
        self.send("answer", option_id="c")
        self.assertEqual(self.state["phase"], "complete")
        self.assertTrue(self.state["feedback"]["theory"])
        self.send("practice", topic_id="t2")
        self.assertEqual(self.state["card"]["answer_kind"], "open")
        self.send("answer", answer="0.625")
        self.assertEqual(self.state["feedback"]["tone"], "success")

        with TestClient(create_app(self.path), base_url="http://localhost") as restarted:
            loaded = restarted.get(f"/api/lessons/{self.state['id']}").json()
            self.assertEqual(loaded, self.state)

    def test_route_uses_diagnostic_evidence(self):
        self.start()
        self.send("answer", option_id="a")
        self.assertIn("пиццы", self.state["card"]["prompt"])
        self.send("answer", option_id="b")
        self.assertEqual(len(self.state["topics"]), 3)
        self.assertEqual(self.state["topics"][0]["title"], "Равные дроби")

    def test_leaving_discovery_does_not_count_as_mastery(self):
        self.route()
        self.send("choose_mode", mode="discovery")
        self.send("show_theory")
        self.assertEqual(self.state["mode"], "guided")
        self.assertTrue(self.state["card"]["theory"])
        self.assertEqual(self.state["topics"][0]["status"], "active")

    def test_battle_is_voluntary_and_does_not_change_progress(self):
        self.route()
        url = f"/api/lessons/{self.state['id']}/actions"
        self.assertEqual(self.client.post(url, json=self.body("battle_start", topic_id="t1")).status_code, 400)
        self.send("choose_mode", mode="guided")
        self.send("answer", option_id="b")
        before = self.state["topics"]
        self.send("battle_start", topic_id="t1")
        self.send("battle_reply", answer="12 меньше 24 и кратно обоим знаменателям.")
        self.assertIn("Хорошее возражение", self.state["battle"]["messages"][-1]["text"])
        self.send("battle_finish")
        self.assertFalse(self.state["battle"]["open"])
        self.assertTrue(self.state["battle"]["summary"])
        self.assertEqual(self.state["topics"], before)

    def test_prepared_lesson_can_explicitly_request_model_actions(self):
        requests = []

        class FakeTutor:
            available = True
            reveal = False
            repeat = False

            async def generate(self, role, instruction, schema, context):
                requests.append(role)
                if schema is Hint:
                    return Hint(text="Ответ — 12." if self.reveal else "Ищите общее кратное знаменателей.")
                if self.repeat:
                    return BattleReply(text=context["дискуссия"][0]["text"].replace("позицию", "позицю"))
                return BattleReply(text="Разделите применимость способа и удобство вычисления.")

        tutor = FakeTutor()
        self.client.app.state.learning.tutor = tutor
        self.route()
        self.send("choose_mode", mode="discovery")
        url = f"/api/lessons/{self.state['id']}/actions"
        tutor.reveal = True
        self.assertEqual(self.client.post(url, json=self.body("hint", use_live=True)).status_code, 503)
        tutor.reveal = False
        self.send("hint", use_live=True)
        self.assertIn("ИИ:", self.state["card"]["hints"][0])
        self.assertEqual(len(self.state["card"]["hints"]), 1)
        self.send("answer", option_id="b")
        self.send("battle_start", topic_id="t1", use_live=True)
        self.assertEqual(self.state["battle"]["source"], "live")
        tutor.repeat = True
        self.assertEqual(self.client.post(url, json=self.body("battle_reply", answer="12 удобнее.")).status_code, 503)
        tutor.repeat = False
        self.send("battle_reply", answer="12 удобнее 24.")
        self.assertEqual(len(self.state["battle"]["messages"]), 3)
        self.assertEqual(requests, ["practice", "practice", "battle", "battle"])

    def test_notes_and_review_use_only_mastered_topics(self):
        self.route()
        url = f"/api/lessons/{self.state['id']}/notes.md"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.send("choose_mode", mode="guided")
        self.send("answer", option_id="b")
        notes = self.client.get(url)
        self.assertEqual(notes.status_code, 200)
        self.assertIn("## Общий знаменатель", notes.text)
        self.assertNotIn("## Сложение дробей", notes.text)
        self.assertNotIn("correct_id", notes.text)
        self.assertTrue(self.state["review"]["next_due"])
        self.assertEqual(self.state["review"]["due"], [])
        now = datetime.now(timezone.utc)
        first = schedule(now=now)
        self.assertTrue(available(first, now + timedelta(days=1)))
        good = after_answer(first, correct=True, now=now)
        bad = after_answer(good, correct=False, now=now)
        self.assertEqual(datetime.fromisoformat(good["due"]) - now, timedelta(days=3))
        self.assertEqual(datetime.fromisoformat(bad["due"]) - now, timedelta(hours=12))

    def test_request_replay_and_browser_boundary(self):
        self.start()
        url = f"/api/lessons/{self.state['id']}/actions"
        payload = self.body("answer", option_id="b")
        self.assertEqual(self.client.post(url, json=payload, headers={"Origin": "https://example.test"}).status_code, 403)
        self.assertEqual(self.client.get("/api/status", headers={"Host": "example.test"}).status_code, 400)
        first = self.client.post(url, json=payload)
        self.assertEqual(first.status_code, 200, first.text)
        second = self.client.post(url, json=payload)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(self.client.post(url, json=payload | {"option_id": "c"}).status_code, 409)
        self.assertEqual(self.client.post(url, json=payload | {"request_id": str(uuid4())}).status_code, 409)


if __name__ == "__main__":
    unittest.main()
