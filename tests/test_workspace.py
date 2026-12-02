import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from main import create_app
from schemas import Assessment, ChatReply, GuidedLessonDraft, Hint, LessonDraft, PlanOnlyTurn, ScopedTurn
from services.llm import ProviderError


class FixtureModel:
    available = True

    def __init__(self):
        self.calls = []
        self.fail = False

    async def generate(self, role, instruction, schema, context):
        if schema.__name__ == "LearnerProfile":
            return schema(claimed=[{"topic": "условия", "source_id": "s1"}],
                          difficulties=[], unfamiliar=[], goals=[])
        if schema.__name__ == "ScopeReview":
            return schema(allowed=True, measures_skill=True)
        self.calls.append((schema, context))
        if self.fail:
            raise ProviderError("Тестовая ошибка провайдера.")
        if issubclass(schema, ScopedTurn):
            evidence = context["результаты проверок"]
            if len(evidence) < 2:
                return schema.model_validate({
                    "kind": "probe", "text": "Уточним исходные знания.", "scope_id": "k1",
                    "question": {"kind": "choice", "prompt": f"Что верно в случае {len(evidence) + 1}?",
                                 "reference": "Проверим на простом примере.", "options": ["Один", "Два", "Три"]},
                })
            return schema(kind="ready", text="Достаточно данных.")
        if schema is PlanOnlyTurn:
            return schema.model_validate({
                "kind": "plan", "text": "Ещё немного практики.",
                "topics": [{"title": "Базовый случай", "summary": "Условие остановки.", "requires": []},
                           {"title": "Рекурсивный шаг", "summary": "Уменьшение задачи.", "requires": [1]}],
            })
        if schema in {LessonDraft, GuidedLessonDraft}:
            if context["режим"] == "discovery":
                return LessonDraft.model_validate({
                    "context": "У нас есть счётчик, который уменьшается.",
                    "question": {"kind": "open", "prompt": "Как остановить срабатывания?",
                                 "reference": "При достижении нуля"},
                    "theory": "В похожем примере проверим границу диапазона.", "ready_for_practice": True,
                })
            return schema.model_validate({
                "theory": "### Идея\n\nБазовый случай возвращает значение без нового вызова.\n\n```python\nreturn 1\n```",
                "question": {"kind": "choice", "prompt": "Что верно?", "options": ["Один", "Два", "Три"],
                             "reference": "Проверим на простом примере."},
                "ready_for_practice": True,
            })
        if schema is ChatReply:
            return schema(text="## Почему это работает\n\n- Разберём границу задачи.")
        if schema is Assessment:
            return schema(outcome="incorrect", feedback="Укажите условие выхода.")
        if schema is Hint:
            return schema(text="Проверьте, должно ли условие измениться на последнем шаге.")
        raise AssertionError(schema)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "chat.sqlite3"
        self.model = FixtureModel()
        self.client = TestClient(create_app(self.db_path, self.model), base_url="http://localhost")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def start(self, source="demo", **kwargs):
        response = self.client.post("/api/lessons", json={"source": source, "goal": "Разобраться в рекурсии", **kwargs})
        self.assertEqual(response.status_code, 201, response.text)
        self.chat = response.json()
        self.url = f"/api/lessons/{self.chat['id']}"

    def payload(self, kind, **kwargs):
        card = self.chat["review"]["card"] or self.chat["card"]
        return {"request_id": str(uuid4()), "revision": self.chat["revision"], "kind": kind,
                "item_id": card["id"] if card else None, **kwargs}

    def act(self, kind, **kwargs):
        response = self.client.post(f"{self.url}/actions", json=self.payload(kind, **kwargs))
        self.assertEqual(response.status_code, 200, response.text)
        self.chat = response.json()
        return self.chat

    def test_mode_switches_keep_history_and_do_not_grant_mastery(self):
        self.start(mode="discovery")
        self.act("unknown")
        self.assertIn("пиццы", self.chat["card"]["prompt"])
        self.act("answer", option_id="b")
        self.assertEqual(self.chat["mode"], "discovery")
        self.act("set_mode", mode="guided")
        guided_id = self.chat["card"]["id"]
        history = self.chat["transcript"]
        self.act("set_mode", mode="discovery")
        self.assertNotEqual(self.chat["card"]["id"], guided_id)
        self.assertEqual(self.chat["transcript"][:len(history)], history)
        self.assertTrue(self.chat["card"]["context"])
        self.assertIsNone(self.chat["card"]["theory"])
        stale = self.payload("unknown", item_id=guided_id)
        self.assertEqual(self.client.post(f"{self.url}/actions", json=stale).status_code, 409)
        for i in range(1, 4):
            self.act("unknown")
            self.assertEqual(len(self.chat["card"]["hints"]), i)
        self.assertEqual(self.client.post(f"{self.url}/actions", json=self.payload("hint")).status_code, 400)
        self.act("unknown")
        self.assertEqual(self.chat["mode"], "guided")
        self.assertTrue(self.chat["card"]["theory"])
        self.assertEqual({t["status"] for t in self.chat["topics"]}, {"active", "unseen"})
        self.assertNotIn("correct_id", str(self.chat["transcript"]))
        self.assertNotIn("reference", str(self.chat["transcript"]))
        with TestClient(create_app(self.db_path), base_url="http://localhost") as restarted:
            self.assertEqual(restarted.get(self.url).json(), self.chat)

    def test_live_contract_carries_context_and_preserves_state_on_failure(self):
        self.start("live", goal="Знаю условия. Хочу разобраться в рекурсии.")
        self.act("next")
        for _ in range(2):
            self.assertEqual([o["id"] for o in self.chat["card"]["options"]], list("abc"))
            correct = next(o["id"] for o in self.chat["card"]["options"] if o["text"] == "Один")
            self.act("answer", option_id=correct, answer="Не подменять подтверждённый выбор")
        self.assertEqual(sum(m.get("text") == "Один" for m in self.chat["transcript"]), 2)
        self.act("set_mode", mode="guided")
        self.assertIn("```python", self.chat["transcript"][-1]["text"])
        self.act("next")
        self.act("set_mode", mode="discovery")
        self.assertEqual(self.chat["card"]["answer_kind"], "open")
        card = self.chat["card"]
        self.act("answer", answer="Сменить направление")
        self.act("hint")
        self.assertEqual(self.model.calls[-1][1]["ход мысли ученика"], "Сменить направление")
        self.act("ask", answer="Чем условие отличается от счётчика?")
        context = self.model.calls[-1][1]
        self.assertEqual(context["активная карточка"], card["prompt"])
        self.assertNotIn("При достижении нуля", str(context))
        self.assertTrue(self.chat["transcript"][-1]["text"].startswith("## "))
        before = self.chat
        self.model.fail = True
        response = self.client.post(f"{self.url}/actions", json=self.payload("ask", answer="Ещё вопрос"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.client.get(self.url).json(), before)

    def test_search_rename_download_and_delete_with_turns(self):
        self.start()
        self.act("ask", answer="Зачем нужны дроби?")
        original_log = self.chat["transcript"]
        cross = {"Origin": "https://example.test"}
        self.assertEqual(self.client.patch(self.url, json={"title": "Переименованный"}, headers=cross).status_code, 403)
        self.assertEqual(self.client.delete(self.url, headers=cross).status_code, 403)
        renamed = self.client.patch(self.url, json={"title": "Новая цель"}).json()
        self.assertEqual(renamed["transcript"], original_log)
        self.assertEqual([i["id"] for i in self.client.get("/api/lessons", params={"q": "НОВАЯ"}).json()], [self.chat["id"]])
        self.assertEqual(self.client.get("/api/lessons", params={"q": "вне запроса"}).json(), [])
        exported = self.client.get(f"{self.url}/chat.md")
        self.assertIn("attachment", exported.headers["Content-Disposition"])
        self.assertIn("Зачем нужны дроби?", exported.text)
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get("/api/lessons").json(), [])

    def test_due_review_and_battle_are_inline_and_isolated(self):
        self.start()
        self.act("answer", option_id="b")
        self.act("answer", option_id="a")
        self.act("set_mode", mode="guided")
        self.act("answer", option_id="b")
        self.act("next")
        card = self.chat["card"]
        with patch("services.learning.review.available", return_value=True):
            self.act("review_start", topic_id="t1")
        self.assertEqual(self.chat["transcript"][-1]["card"]["kind"], "review")
        self.act("review_unknown")
        self.assertEqual(self.chat["card"], card)
        self.act("battle_start", topic_id="t1")
        self.act("battle_reply", answer="Меньшее кратное удобнее.")
        self.act("battle_finish")
        self.assertEqual(self.chat["card"], card)
        battle = [item for item in self.chat["transcript"] if item.get("channel") == "battle"]
        self.assertEqual([item["role"] for item in battle], ["tutor", "learner", "tutor", "tutor"])
        self.assertEqual(battle[-1]["title"], "Итог дискуссии")

    def test_provider_settings_never_echo_keys_and_reset_on_endpoint_change(self):
        with TestClient(create_app(self.db_path), base_url="http://localhost") as client:
            url = "/api/settings"
            body = {"url": "https://example.test/v1", "model": "fixture", "key": "TEST_SECRET_NOT_REAL"}
            self.assertEqual(client.put(url, json=body, headers={"Origin": "https://example.test"}).status_code, 403)
            saved = client.put(url, json=body)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertTrue(saved.json()["has_key"])
            self.assertNotIn(body["key"], saved.text + client.get(url).text)
            invalid = client.put(url, json=body | {"key": "Z" * 1001})
            self.assertEqual(invalid.status_code, 422)
            self.assertNotIn("Z" * 1000, invalid.text)
            self.assertEqual(client.put(url, json=body | {"url": "http://example.test/v1"}).status_code, 503)
            updated = client.put(url, json=body | {"key": "", "url": "https://other.example.test/v1"})
            self.assertFalse(updated.json()["has_key"])
            self.assertFalse(client.get("/api/status").json()["live_available"])
