import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from main import create_app
from services.llm import ProviderError


OPEN_PROBE = {
    "kind": "probe", "text": "Посмотрим, от чего можно оттолкнуться.",
    "question": {"kind": "open", "prompt": "Как программа может прочитать файл?",
                 "reference": "Открыть файл, прочитать и закрыть его."},
}
TOPICS = [
    {"title": "HTTP без магии", "summary": "Как устроена пара запрос–ответ.", "requires": []},
    {"title": "Маршруты FastAPI", "summary": "Как связать URL и функцию.", "requires": [1]},
    {"title": "Валидация данных", "summary": "Как проверить форму запроса.", "requires": [2]},
]


class ScriptedTutor:
    available = True

    def __init__(self):
        self.results = []
        self.calls = []

    async def generate(self, role, instruction, schema, context):
        self.calls.append((role, schema.__name__, context))
        next_result = self.results.pop(0)
        if isinstance(next_result, Exception):
            raise next_result
        try:
            return schema.model_validate(next_result)
        except ValidationError as error:
            raise ProviderError("Некорректный результат.") from error


class AdaptiveLearning(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db_path = Path(directory.name) / "chat.sqlite3"
        self.tutor = ScriptedTutor()
        self.client = TestClient(create_app(self.db_path, self.tutor), base_url="http://localhost")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def start(self, goal):
        response = self.client.post("/api/lessons", json={"source": "live", "goal": goal})
        self.assertEqual(response.status_code, 201, response.text)
        self.state = response.json()
        self.url = f"/api/lessons/{self.state['id']}"
        self.assertEqual(self.state["phase"], "intro")
        self.assertEqual(self.state["mode"], "guided")
        self.assertIsNone(self.state["card"])
        self.assertEqual(self.state["transcript"], [{"kind": "message", "role": "learner", "text": goal}])

    def action(self, kind, expect=200, **extra):
        body = {"request_id": str(uuid4()), "revision": self.state["revision"], "kind": kind}
        if self.state["card"]:
            body["item_id"] = self.state["card"]["id"]
        response = self.client.post(f"{self.url}/actions", json=body | extra)
        self.assertEqual(response.status_code, expect, response.text)
        if expect == 200:
            self.state = response.json()
        return response

    def test_broad_goal_clarifies_before_any_card(self):
        goal = "Хочу изучать программирование"
        clarification = "Хочу писать небольшие Python-скрипты для файлов"
        self.tutor.results.extend([
            {"kind": "clarify", "text": "Какую задачу хотите научиться решать?"},
            OPEN_PROBE,
        ])
        self.start(goal)
        self.action("next")
        self.assertEqual(self.state["phase"], "clarify")
        self.assertIsNone(self.state["card"])
        self.assertEqual(self.tutor.calls[0][2]["цель"], goal)
        self.action("clarify", answer=clarification)
        self.assertEqual(self.state["phase"], "diagnosis")
        self.assertEqual(self.state["card"]["answer_kind"], "open")
        self.assertEqual(self.tutor.calls[1][2]["уточнения"][0]["ответ"], clarification)
        log = self.state["transcript"]
        self.assertEqual([event.get("text") for event in log], [
            goal, "Какую задачу хотите научиться решать?", clarification, OPEN_PROBE["text"], None,
        ])

    def test_probe_uses_evidence_without_fixed_count(self):
        goal = "Я знаю Python, функции и классы. Хочу изучить FastAPI"
        for count in (1, 3):
            with self.subTest(count=count):
                probes = [OPEN_PROBE | {"question": OPEN_PROBE["question"] | {"prompt": f"Вопрос {i}?"}}
                          for i in range(count)]
                self.tutor.results[:] = probes[:2]
                for later_probe in probes[2:]:
                    self.tutor.results.extend([{"outcome": "uncertain", "feedback": "Нужны подробности."}, later_probe])
                if count > 1:
                    self.tutor.results.append({"outcome": "uncertain", "feedback": "Нужны подробности."})
                self.tutor.results.append({"kind": "plan", "text": "Начнём с HTTP.", "topics": TOPICS})
                self.start(goal)
                self.action("next")
                for n in range(count):
                    self.assertEqual(self.state["phase"], "diagnosis")
                    self.action("unknown" if n == 0 else "answer", **({} if n == 0 else {"answer": "Через HTTP"}))
                self.assertEqual(self.state["phase"], "plan")
                self.assertEqual([topic["title"] for topic in self.state["topics"]], [t["title"] for t in TOPICS])
                self.assertEqual(self.state["topics"][2]["requires"], ["t2"])
                self.assertEqual(self.state["transcript"][-1]["kind"], "plan")
                evidence = self.tutor.calls[-1][2]["наблюдения"]
                self.assertEqual(len(evidence), count)
                self.assertEqual(evidence[0]["outcome"], "uncertain")
                self.assertEqual(evidence[0]["answer"], "Не знаю")
                self.assertEqual(evidence[0]["kind"], "open")
                if count > 1:
                    self.assertEqual(evidence[-1]["answer"], "Через HTTP")

    def test_intro_and_probe_failures_are_retryable(self):
        self.tutor.results.extend([
            ProviderError("Временно нет доступа."), OPEN_PROBE,
            {"kind": "plan", "text": "Недопустимый маршрут", "topics": [TOPICS[2]]},
            {"kind": "plan", "text": "Начнём с HTTP.", "topics": TOPICS},
        ])
        goal = "Хочу изучить английский язык. Мой уровень A2"
        self.start(goal)
        self.action("next", expect=503)
        with TestClient(create_app(self.db_path, self.tutor), base_url="http://localhost") as restarted:
            self.assertEqual(restarted.get(self.url).json(), self.state)
        self.action("next")
        self.action("unknown", expect=503)
        self.assertEqual(self.client.get(self.url).json(), self.state)
        self.action("unknown")
        self.assertEqual(self.state["phase"], "plan")
