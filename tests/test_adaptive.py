import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from main import create_app
from models import Lesson, Turn
from schemas import LearnerProfile
from services import probe_scope
from services.llm import ProviderError


OPEN_PROBE = {
    "kind": "probe", "text": "Посмотрим, от чего можно оттолкнуться.",
    "question": {"kind": "open", "prompt": "Как программа может прочитать файл?",
                 "reference": "Открыть файл, прочитать и закрыть его."},
}
SCOPED_PROBE = OPEN_PROBE | {"scope_id": "k1"}
TOPICS = [
    {"title": "HTTP без магии", "summary": "Как устроена пара запрос–ответ.", "requires": []},
    {"title": "Маршруты FastAPI", "summary": "Как связать URL и функцию.", "requires": [1]},
    {"title": "Валидация данных", "summary": "Как проверить форму запроса.", "requires": [2]},
]
GUIDED = {
    "theory": "## Запрос и ответ\n\nКлиент отправляет запрос. Сервер возвращает ответ: например, JSON со списком книг.",
    "question": {"kind": "open", "prompt": "Кто формирует ответ со списком книг и почему?",
                 "reference": "Сервер формирует тело HTTP-ответа."},
    "ready_for_practice": True,
}
CHOICE_CHECK = {
    "theory": "Ответ содержит код состояния и данные. Например, код 200 сообщает об успехе.",
    "question": {"kind": "choice", "prompt": "Что проверяет клиент, чтобы узнать об успехе?",
                 "reference": "Проверка кода состояния сообщения.",
                 "options": ["Код состояния", "Длину адреса", "Имя обработчика"]},
    "ready_for_practice": True,
}
PRACTICE = {
    "context": "Представьте экран каталога. У приложения есть адрес /books.",
    "question": {"kind": "open", "prompt": "Опишите обмен сообщениями при загрузке списка.",
                 "reference": "Клиент отправляет GET /books; сервер возвращает JSON."},
    "ready_for_practice": False,
}
PRACTICE_AGAIN = PRACTICE | {
    "context": "Есть экран магазина и адрес /products.",
    "question": PRACTICE["question"] | {
        "prompt": "Опишите обмен для экрана магазина.",
        "reference": "GET /products от клиента; сервер отвечает списком товаров.",
    },
}
DISCOVERY = GUIDED | {
    "context": "Есть браузер и сервер. По адресу /books можно получить список книг.",
    "question": GUIDED["question"] | {"prompt": "Кто определяет содержимое списка? Объясните."},
}
CORRECT = {"outcome": "correct", "feedback": "Подход применён верно."}
INCORRECT = {"outcome": "incorrect", "feedback": "Не перепутайте роли отправителя и получателя."}
UNCERTAIN = {"outcome": "uncertain", "feedback": "Уточните, что именно передаёт сервер."}


class ScriptedTutor:
    available = True

    def __init__(self):
        self.results = []
        self.calls = []
        self.instructions = []
        self.profile = {"claimed": [], "difficulties": [], "unfamiliar": [], "goals": []}
        self.scope_allowed = True
        self.scope_reviews = []
        self.skill_reviews = []
        self.boundary_reviews = []

    async def generate(self, role, instruction, schema, context):
        if schema.__name__ == "LearnerProfile":
            sources = context["фрагменты ученика"]
            return schema.model_validate({group: [
                {"topic": item["topic"], "source_id": next(
                    key for key, text in sources.items() if item["quote"].casefold() in text.casefold()
                )} for item in claims
            ] for group, claims in self.profile.items()})
        if schema.__name__ == "ScopeReview":
            self.scope_reviews.append(context)
            review = {"allowed": self.boundary_reviews.pop(0) if self.boundary_reviews else self.scope_allowed}
            if "measures_skill" in schema.model_fields:
                review["measures_skill"] = self.skill_reviews.pop(0) if self.skill_reviews else True
            return schema.model_validate(review)
        self.calls.append((role, schema.__name__, context))
        self.instructions.append(instruction)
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

    def claims(self, *pairs):
        self.tutor.profile["claimed"] = [{"topic": topic, "quote": quote} for topic, quote in pairs]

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
            {"kind": "plan", "text": "Начнём с опоры.", "topics": TOPICS},
        ])
        self.start(goal)
        self.action("next")
        self.assertEqual(self.state["phase"], "clarify")
        self.assertIsNone(self.state["card"])
        self.assertEqual(self.tutor.calls[0][2]["цель"], goal)
        self.action("clarify", answer=clarification)
        self.assertEqual(self.state["phase"], "plan")
        self.assertIsNone(self.state["card"])
        self.assertEqual(self.tutor.calls[1][2]["уточнения"][0]["ответ"], clarification)
        log = self.state["transcript"]
        self.assertEqual([event.get("text") for event in log], [
            goal, "Какую задачу хотите научиться решать?", clarification, None,
        ])

    def test_long_goals_and_messages_survive_the_api_and_storage(self):
        long_text = ("代码🐍\n\t" * 2800).strip()
        self.tutor.results.extend([{"kind": "clarify", "text": "Что хотите уметь?"},
                                    {"kind": "plan", "text": "Начнём с опоры.", "topics": TOPICS}])
        self.start(long_text)
        self.assertEqual(self.state["goal"], long_text)
        self.assertLessEqual(len(self.state["title"]), 180)
        self.action("next")
        self.action("clarify", answer=long_text)
        self.assertEqual(self.client.get(self.url).json()["transcript"][-2]["text"], long_text)
        self.action("clarify", expect=422, answer="я" * 20001)

    def test_self_report_cannot_produce_a_map_before_diagnosis(self):
        self.claims(("основы Python", "Я немного знаю Python"))
        self.tutor.results.extend([{"kind": "plan", "text": "Рано публиковать.", "topics": TOPICS}, SCOPED_PROBE])
        self.start("Я немного знаю Python. Знаком с переменными, условиями и циклами. Хочу научиться создавать самостоятельные программы")
        self.action("next", expect=503)
        self.assertEqual(self.client.get(self.url).json(), self.state)
        self.action("next")
        self.assertEqual(self.state["phase"], "diagnosis")
        self.assertFalse(self.state["topics"])

    def test_vague_programming_goal_cannot_start_a_subject_test(self):
        self.start("Хочу изучать программирование")
        self.tutor.results.extend([OPEN_PROBE, {"kind": "clarify", "text": "Что хотите научиться делать?"}])
        self.action("next", expect=503)
        self.action("next")
        self.assertEqual(self.state["phase"], "clarify")
        self.assertIsNone(self.state["card"])

    def test_open_diagnostic_assesses_before_planning_with_evidence(self):
        self.claims(("Python", "Я знаю Python"))
        self.start("Я знаю Python. Хочу научиться обрабатывать файлы.")
        self.tutor.results.append(SCOPED_PROBE)
        self.action("next")
        self.tutor.results.extend([
            {"kind": "ready", "text": "Достаточно.", "diagnostic_assessment": CORRECT},
            {"kind": "plan", "text": "Вы показали порядок действий.", "topics": TOPICS},
        ])
        self.action("answer", answer="Открыть файл через with и прочитать его.")
        self.assertEqual(self.state["phase"], "plan")
        self.assertEqual([call[1] for call in self.tutor.calls], ["FirstScopedTurn", "ScopedAssessmentTurn", "PlanOnlyTurn"])
        self.assertEqual(self.tutor.calls[-2][2]["оцениваемый ответ"]["ответ"], "Открыть файл через with и прочитать его.")
        self.assertIn("правильный вариант первым", self.tutor.instructions[-2])
        self.assertEqual(self.tutor.calls[-1][2]["наблюдения"][-1]["outcome"], "correct")

    def test_future_topic_question_is_not_published_by_the_api(self):
        goal = "Знаю функции Python. Хочу изучить FastAPI."
        self.tutor.profile = {"claimed": [{"topic": "функции Python", "quote": "Знаю функции Python"}],
                              "difficulties": [], "unfamiliar": [],
                              "goals": [{"topic": "FastAPI", "quote": "Хочу изучить FastAPI"}]}
        self.tutor.results.append(OPEN_PROBE | {"question": OPEN_PROBE["question"] | {
            "prompt": "Напишите обработчик GET в FastAPI."}})
        self.start(goal)
        self.action("next", expect=503)
        self.assertEqual(self.client.get(self.url).json(), self.state)

    def test_scoped_question_cannot_smuggle_future_material_under_a_known_id(self):
        goal = "Знаю функции Python. FastAPI никогда не изучал."
        self.tutor.profile = {"claimed": [{"topic": "функции Python", "quote": "Знаю функции Python"}],
                              "unfamiliar": [{"topic": "FastAPI", "quote": "FastAPI никогда не изучал"}],
                              "difficulties": [], "goals": []}
        self.tutor.results.append(OPEN_PROBE | {"scope_id": "k1", "question": OPEN_PROBE["question"] | {
            "prompt": "Напишите обработчик GET в FastAPI."}})
        self.start(goal)
        self.action("next", expect=503)
        self.assertEqual(self.tutor.calls[-1][1], "FirstScopedTurn")
        self.assertNotIn("FastAPI", str(self.tutor.calls[-1][2]))

    def test_declared_knowledge_is_separated_from_targets_across_subjects(self):
        for known, future, question in (
            ("функции Python", "FastAPI", "Что вернёт функция без return?"),
            ("HTML и CSS", "JavaScript", "Как CSS выбирает элемент с классом notice?"),
            ("английский A2", "английский B2", "Расскажите о вчерашнем дне двумя простыми предложениями."),
        ):
            with self.subTest(known=known):
                claim, target = f"Знаю {known}", f"Хочу изучить {future}"
                self.tutor.profile = {
                    "claimed": [{"topic": known, "quote": claim}], "difficulties": [], "unfamiliar": [],
                    "goals": [{"topic": future, "quote": target}],
                }
                self.tutor.results.append(OPEN_PROBE | {"scope_id": "k1", "question": OPEN_PROBE["question"] | {
                    "prompt": question}})
                self.start(f"{claim}. {target}.")
                self.action("next")
                self.assertEqual(self.state["card"]["prompt"], question)
                self.assertEqual(self.state["topics"], [])
                scoped = self.tutor.calls[-1][2]
                self.assertEqual(scoped["доступные навыки"], [{"id": "k1", "тема": known}])
                self.assertNotIn(future, str(scoped))
                with Session(self.client.app.state.learning.db.engine) as session:
                    self.assertEqual(session.get(Lesson, self.state["id"]).state["learner_profile"]["goals"],
                                     [{"topic": future, "quote": f"{target}."}])

    def test_unknown_scope_is_not_retested_and_appears_in_plan_context(self):
        self.tutor.profile = {
            "claimed": [{"topic": "циклы", "quote": "Знаю циклы"}], "difficulties": [],
            "unfamiliar": [{"topic": "интегралы", "quote": "Не знаю интегралы"}], "goals": [],
        }
        self.tutor.results.extend([OPEN_PROBE | {"scope_id": "k1"},
                                   {"kind": "plan", "text": "Обучение от проверенной границы.", "topics": TOPICS}])
        self.start("Знаю циклы. Не знаю интегралы.")
        self.action("next")
        self.action("unknown")
        self.assertEqual(self.state["phase"], "plan")
        self.assertEqual(self.tutor.calls[-1][1], "PlanOnlyTurn")
        self.assertIn("интегралы", str(self.tutor.calls[-1][2]))
        self.assertEqual(self.tutor.calls[-1][2]["наблюдения"][-1]["outcome"], "uncertain")

    def test_goal_only_clarification_can_finish_without_subject_testing(self):
        self.tutor.profile["goals"] = [{"topic": "утилиты", "quote": "Хочу писать утилиты"}]
        self.tutor.results.extend([
            {"kind": "clarify", "text": "С чем уже знакомы?"},
            {"kind": "plan", "text": "Начнём с опоры.", "topics": TOPICS},
        ])
        self.start("Хочу писать утилиты.")
        self.action("next")
        self.action("clarify", answer="Например, для сортировки файлов.")
        self.assertEqual(self.state["phase"], "plan")
        self.assertEqual(self.tutor.calls[-1][1], "PlanOnlyTurn")

    def test_empty_profile_cannot_fall_back_to_an_unscoped_question(self):
        self.tutor.results.append(OPEN_PROBE)
        self.start("Хочу разобраться в технике.")
        self.action("next", expect=503)
        self.assertEqual(self.client.get(self.url).json(), self.state)

    def test_profile_saves_actual_source_text_instead_of_a_model_copied_quote(self):
        state = {"goal": "Немного знаю циклы и условия. Хочу изучить интерфейсы.", "clarifications": []}

        class ProfileTutor:
            async def generate(self, role, instruction, schema, context):
                assert schema is LearnerProfile
                assert context["фрагменты ученика"]["s1"] == "Немного знаю циклы и условия."
                return schema.model_validate({
                    "claimed": [{"topic": "условия", "source_id": "s1"}],
                    "difficulties": [], "unfamiliar": [], "goals": [],
                })

        profile = asyncio.run(probe_scope.extract(ProfileTutor(), state))
        self.assertEqual(profile["claimed"], [{"topic": "условия", "quote": "Немного знаю циклы и условия."}])

    def test_scope_review_rejects_unnamed_prerequisite_before_publication(self):
        self.tutor.profile.update(
            claimed=[{"topic": "функции Python", "quote": "Знаю функции Python"}],
            unfamiliar=[{"topic": "декораторы", "quote": "Декораторы не изучал"}],
        )
        self.tutor.scope_allowed = False
        unsafe = SCOPED_PROBE | {"question": OPEN_PROBE["question"] | {
            "prompt": "Что делает @timer над функцией?"}}
        self.tutor.results.extend([unsafe, unsafe])
        self.start("Знаю функции Python. Декораторы не изучал.")
        self.action("next", expect=503)
        self.assertIn("декораторы", str(self.tutor.scope_reviews[-1]))
        self.assertIn("@timer", str(self.tutor.scope_reviews[-1]))
        self.assertEqual(self.client.get(self.url).json(), self.state)

    def test_self_report_card_is_replaced_with_a_task_that_checks_application(self):
        self.claims(("условия Python", "Знаю условия Python"))
        self.tutor.skill_reviews[:] = [False, True]
        self.tutor.results.extend([
            SCOPED_PROBE | {"question": OPEN_PROBE["question"] | {
                "prompt": "Что вы хотите сделать или уже умеете?"}},
            SCOPED_PROBE | {"question": OPEN_PROBE["question"] | {
                "prompt": "Для какого значения x сработает ветка `if x > 3`?"}},
        ])
        self.start("Знаю условия Python. Хочу писать программы.")
        self.action("next")
        self.assertIn("if x > 3", self.state["card"]["prompt"])
        self.assertEqual(len(self.tutor.scope_reviews), 2)

    def test_initial_question_rejected_on_scope_is_regenerated_before_showing(self):
        self.claims(("функции Python", "Знаю функции Python"))
        self.tutor.boundary_reviews[:] = [False, True]
        self.tutor.results.extend([
            SCOPED_PROBE | {"question": OPEN_PROBE["question"] | {"prompt": "Что делает @timer?"}},
            SCOPED_PROBE | {"question": OPEN_PROBE["question"] | {"prompt": "Что возвращает `def f(): return 2`?"}},
        ])
        self.start("Знаю функции Python. Хочу изучить декораторы.")
        self.action("next")
        self.assertIn("return 2", self.state["card"]["prompt"])

    def test_scope_review_does_not_publish_a_reworded_missed_question(self):
        self.tutor.profile["claimed"] = [
            {"topic": "циклы", "quote": "Знаю циклы и range"},
            {"topic": "range", "quote": "Знаю циклы и range"},
        ]
        first = OPEN_PROBE["question"] | {"prompt": "Сколько раз выполнится тело for i in range(3)?"}
        second = first | {"prompt": "Сколько итераций даст for n in range(3)?"}
        self.tutor.results.extend([
            OPEN_PROBE | {"scope_id": "k1", "question": first},
            OPEN_PROBE | {"scope_id": "k2", "question": second},
            {"kind": "plan", "text": "Вернёмся к итерациям.", "topics": TOPICS},
        ])
        self.start("Знаю циклы и range.")
        self.action("next")
        self.tutor.scope_allowed = False
        self.action("unknown")
        self.assertEqual(self.state["phase"], "plan")
        self.assertIn(first["prompt"], str(self.tutor.scope_reviews[-1]))
        self.assertIn(second["prompt"], str(self.tutor.scope_reviews[-1]))

    def test_explicit_correction_during_diagnosis_reaches_the_planner(self):
        self.tutor.profile["claimed"] = [
            {"topic": "функции Python", "quote": "Знаю функции Python"},
            {"topic": "классы Python", "quote": "Знаю классы Python"},
        ]
        self.tutor.results.append(OPEN_PROBE | {"scope_id": "k2"})
        self.start("Знаю функции Python. Знаю классы Python.")
        self.action("next")
        correction = "Классы Python я ещё не изучал."
        self.tutor.profile["claimed"].pop()
        self.tutor.profile["unfamiliar"] = [{"topic": "классы Python", "quote": correction}]
        self.tutor.results.extend([
            OPEN_PROBE | {"scope_id": "k1", "question": OPEN_PROBE["question"] | {
                "prompt": "Что вернёт функция без return?"}},
            {"kind": "plan", "text": "Начнём с основ классов.", "topics": TOPICS},
        ])
        self.action("ask", answer=correction)
        self.assertEqual(self.state["phase"], "diagnosis")
        self.assertIn("return", self.state["card"]["prompt"])
        self.action("unknown")
        self.assertIn(correction, str(self.tutor.calls[-1][2]["профиль ученика"]["unfamiliar"]))

    def test_repeated_unknown_answers_stop_escalating(self):
        self.claims(("чтение файлов", "Знаю чтение файлов"), ("переменные", "и переменные"),
                    ("условия", "и условия"))
        self.start("Знаю чтение файлов и переменные и условия.")
        second = SCOPED_PROBE | {"scope_id": "k2", "question": OPEN_PROBE["question"] | {"prompt": "Как хранить одно значение?"}}
        self.tutor.results.extend([SCOPED_PROBE, second, {"kind": "plan", "text": "Начнём с опоры.", "topics": TOPICS}])
        self.action("next")
        self.action("unknown")
        self.action("unknown")
        self.assertEqual(self.tutor.calls[-1][1], "PlanOnlyTurn")
        self.assertEqual(self.state["phase"], "plan")
        self.assertIsNone(self.state["card"])

    def test_probe_uses_evidence_without_fixed_count(self):
        goal = "Я знаю Python, функции и классы. Хочу изучить FastAPI"
        self.claims(("функции Python", "Я знаю Python, функции и классы"))
        for count in (1, 3):
            with self.subTest(count=count):
                probes = [SCOPED_PROBE | {"question": OPEN_PROBE["question"] | {"prompt": f"Вопрос {i}?"}}
                          for i in range(count)]
                grade = {"diagnostic_assessment": CORRECT}
                self.tutor.results[:] = [probes[0], *(probe | grade for probe in probes[1:]),
                                         {"kind": "ready", "text": "Достаточно."} | grade,
                                         {"kind": "plan", "text": "Начнём с HTTP.", "topics": TOPICS}]
                self.start(goal)
                self.action("next")
                for n in range(count):
                    self.assertEqual(self.state["phase"], "diagnosis")
                    self.action("answer", answer="Объявить функцию через def.")
                self.assertEqual(self.state["phase"], "plan")
                self.assertEqual([topic["title"] for topic in self.state["topics"]], [t["title"] for t in TOPICS])
                self.assertEqual(self.state["topics"][2]["requires"], ["t2"])
                self.assertEqual(self.state["transcript"][-1]["kind"], "plan")
                with Session(self.client.app.state.learning.db.engine) as session:
                    evidence = session.get(Lesson, self.state["id"]).state["observations"]
                self.assertEqual(len(evidence), count)
                self.assertEqual(evidence[0]["outcome"], "correct")
                self.assertEqual(evidence[0]["answer"], "Объявить функцию через def.")
                self.assertEqual(evidence[0]["kind"], "open")
                if count > 1:
                    self.assertEqual(evidence[-1]["answer"], "Объявить функцию через def.")

    def test_intro_and_probe_failures_are_retryable(self):
        self.claims(("английский A2", "Мой уровень A2"))
        self.tutor.results.extend([
            ProviderError("Временно нет доступа."), SCOPED_PROBE,
            {"kind": "plan", "text": "Недопустимый маршрут", "topics": [TOPICS[2]]},
            {"kind": "plan", "text": "Недопустимый тип",
             "topics": [TOPICS[0], TOPICS[1] | {"requires": [True]}]},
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
        self.action("unknown", expect=503)
        self.assertEqual(self.client.get(self.url).json(), self.state)
        self.action("unknown")
        self.assertEqual(self.state["phase"], "plan")

    def test_restart_releases_pending_turn(self):
        self.claims(("файлы", "Умею читать файлы"))
        self.tutor.results.extend([SCOPED_PROBE, {"kind": "plan", "text": "Начнём с HTTP.", "topics": TOPICS}])
        self.start("Умею читать файлы. Хочу понять HTTP на примерах.")
        self.action("next")
        previously_saved = self.state
        lesson_id = self.state["id"]
        pending_id = str(uuid4())
        with self.client.app.state.learning.db.write() as session:
            session.get(Lesson, lesson_id).active_request = pending_id
            session.add(Turn(lesson_id=lesson_id, request_id=pending_id, payload={}, status="running"))
        with TestClient(create_app(self.db_path, self.tutor), base_url="http://localhost") as restarted:
            self.assertEqual(restarted.get(self.url).json(), previously_saved)
            with Session(restarted.app.state.learning.db.engine) as session:
                self.assertEqual(session.get(Turn, (lesson_id, pending_id)).status, "failed")
            response = restarted.post(f"{self.url}/actions", json={
                "request_id": str(uuid4()), "revision": previously_saved["revision"], "kind": "unknown",
                "item_id": previously_saved["card"]["id"],
            })
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["phase"], "plan")

    def test_isolated_launch_does_not_open_the_default_database(self):
        separate = self.db_path.with_name("isolated.sqlite3")
        unused_root = self.db_path.parent / "unused-root"
        with patch("main.ROOT", unused_root), patch.dict(os.environ, {"MARSHO_DB_PATH": str(separate)}):
            with TestClient(create_app(tutor=self.tutor), base_url="http://localhost") as isolated:
                response = isolated.post("/api/lessons", json={"source": "live", "goal": "Понять HTTP"})
                self.assertEqual(response.status_code, 201)
        self.assertTrue(separate.exists())
        self.assertFalse((unused_root / "data").exists())

    def route(self, topics=TOPICS):
        self.claims(("основы Python", "Я знаю Python, функции и классы"))
        self.tutor.results.extend([SCOPED_PROBE, {"kind": "plan", "text": "Начнём с HTTP.", "topics": topics}])
        self.start("Я знаю Python, функции и классы. Хочу изучить FastAPI")
        self.action("next")
        self.action("unknown")
        self.assertEqual(self.state["phase"], "plan")

    def test_explicit_beginners_use_planning_without_a_diagnostic_card(self):
        examples = (
            "Хочу изучить Python с нуля. Я ничего не знаю о программировании",
            "Хочу изучить английский язык с нуля",
            "Хочу понять геометрию. Никогда не изучал эту тему",
            "Хочу понять музыку. Я полный новичок",
            "Python с нуля",
            "Английский с нуля",
            "Хочу изучить немецкий язык с абсолютного нуля",
            "Я новичок в Python",
        )
        for goal in examples:
            with self.subTest(goal=goal):
                self.tutor.results.append({"kind": "plan", "text": "Начнём с основ.", "topics": TOPICS})
                self.start(goal)
                self.action("next")
                self.assertEqual(self.tutor.calls[-1][1], "BeginnerTurn")
                self.assertIsNone(self.state["card"])
                self.assertEqual(self.state["phase"], "plan")
                self.assertEqual(self.state["topics"][1]["requires"], ["t1"])
                with TestClient(create_app(self.db_path, self.tutor), base_url="http://localhost") as restarted:
                    self.assertEqual(restarted.get(self.url).json()["topics"], self.state["topics"])

    def test_beginner_in_clarification_switches_to_planning(self):
        self.tutor.results.extend([
            {"kind": "clarify", "text": "Что хотите уметь делать?"},
            {"kind": "plan", "text": "Начнём с простых действий.", "topics": TOPICS},
        ])
        self.start("Хочу научиться программировать")
        self.action("next")
        self.action("clarify", answer="Начинаю с нуля. Хочу писать скрипты на Python.")
        self.assertEqual([call[1] for call in self.tutor.calls], ["ClarifyTurn", "BeginnerTurn"])
        self.assertIsNone(self.state["card"])
        self.assertEqual(self.state["phase"], "plan")

    def test_beginner_statement_during_diagnosis_is_not_graded(self):
        for incoming in ("answer", "ask"):
            with self.subTest(incoming=incoming):
                self.tutor.results.extend([
                    SCOPED_PROBE, {"kind": "plan", "text": "Начнём с основ.", "topics": TOPICS},
                ])
                self.claims(("Python", "Знаю Python"))
                self.start("Знаю Python. Хочу научиться программировать.")
                self.action("next")
                self.claims()
                self.action(incoming, answer="Я абсолютный новичок.")
                self.assertEqual(self.tutor.calls[-1][1], "BeginnerTurn")
                self.assertEqual(self.state["phase"], "plan")
                self.assertIsNone(self.state["card"])

    def test_experience_keeps_diagnostics_without_retesting_known_prerequisites(self):
        goal = "Я знаю HTML и CSS, хочу изучить JavaScript"
        self.claims(("HTML и CSS", "Я знаю HTML и CSS"))
        self.tutor.results.extend([
            SCOPED_PROBE | {"question": OPEN_PROBE["question"] | {
                "prompt": "Как выбрать элемент с классом button в CSS?"}},
            {"kind": "plan", "text": "Перейдём к поведению страницы.", "topics": [
                {"title": "События JavaScript", "summary": "Реакция на нажатие.", "requires": []}]},
        ])
        self.start(goal)
        self.action("next")
        self.assertEqual(self.state["phase"], "diagnosis")
        self.assertNotIn("JavaScript", str(self.tutor.calls[-1][2]))
        self.action("unknown")
        self.assertEqual([topic["title"] for topic in self.state["topics"]], ["События JavaScript"])

    def test_building_a_project_from_scratch_is_not_a_beginner_declaration(self):
        self.claims(("Python", "Я знаю Python"))
        self.tutor.results.append(SCOPED_PROBE)
        self.start("Я знаю Python, хочу написать API с нуля")
        self.action("next")
        self.assertEqual(self.state["phase"], "diagnosis")
        self.claims()
        self.tutor.results.append({"kind": "clarify", "text": "Что уже знаете о Python?"})
        self.start("Python не с нуля")
        self.action("next")
        self.assertEqual(self.state["phase"], "clarify")

    def test_not_knowing_the_application_does_not_override_subject_experience(self):
        self.claims(("Python", "Я хорошо знаю Python"))
        self.tutor.results.append(SCOPED_PROBE)
        self.start("Я хорошо знаю Python, но ничего не знаю о ваших курсах. Хочу разобраться в asyncio.")
        self.action("next")
        self.assertEqual(self.state["phase"], "diagnosis")

    def test_map_survives_theory_error_then_full_theory_precedes_check(self):
        self.route(TOPICS[:1])
        before = self.state
        theory = "## Как устроен ответ\n\n" + ("Сервер формирует тело HTTP-ответа; клиент обрабатывает полученные данные. " * 25)
        theory += "\n\n### Пример\n\n```json\n{\"books\": []}\n```\n\nСписок пуст, но ответ получен."
        self.assertGreater(len(theory), 1400)
        self.tutor.results.extend([
            ProviderError("Временно нет доступа."), GUIDED | {"theory": theory}, CORRECT, PRACTICE,
        ])
        self.action("next", expect=503)
        self.assertEqual(self.client.get(self.url).json(), before)
        self.action("next")
        self.assertIsNone(self.state["card"])
        self.assertEqual(self.state["next_step"], "check")
        self.assertEqual(self.state["transcript"][-1]["text"], theory.strip())
        self.assertEqual(self.state["transcript"][-1]["title"], TOPICS[0]["title"])
        self.assertNotIn(GUIDED["question"]["prompt"], str(self.state["transcript"]))
        with TestClient(create_app(self.db_path, self.tutor), base_url="http://localhost") as restarted:
            self.assertEqual(restarted.get(self.url).json(), self.state)
        calls = len(self.tutor.calls)
        self.action("next")
        self.assertEqual(len(self.tutor.calls), calls)
        self.assertEqual(self.state["card"]["prompt"], GUIDED["question"]["prompt"])
        self.action("answer", answer="Сервер.")
        self.action("next")
        self.assertEqual(self.state["card"]["kind"], "practice")
        self.assertIn("### Пример", str(self.tutor.calls[-1][2]))

    def test_check_then_independent_practice_controls_mastery(self):
        self.route()
        repair = GUIDED | {
            "theory": "Клиент инициирует обмен. Сервер отвечает; в браузере виден результат ответа.",
            "question": GUIDED["question"] | {"prompt": "Кто отвечает браузеру при загрузке страницы?"},
        }
        self.tutor.results.extend([GUIDED, INCORRECT, repair, CORRECT, PRACTICE,
                                   UNCERTAIN, INCORRECT, CORRECT, PRACTICE_AGAIN, CORRECT])
        self.action("next")
        self.assertEqual(self.state["transcript"][-1]["text"], GUIDED["theory"])
        self.action("next")
        self.action("answer", answer="Ответ формирует браузер.")
        self.assertEqual(self.state["topics"][0]["status"], "active")
        self.assertEqual(self.state["feedback"]["text"], INCORRECT["feedback"])
        self.action("next")
        self.assertIn("Ответ формирует браузер.", str(self.tutor.calls[-1][2]))
        self.assertEqual(self.state["card"]["prompt"], repair["question"]["prompt"])
        self.action("answer", answer="Сервер.")
        self.assertEqual(self.state["topics"][0]["status"], "active")
        self.assertEqual(self.state["topics"][1]["status"], "unseen")
        self.assertEqual(self.client.get(self.url + "/notes.md").status_code, 404)
        self.action("next")
        self.assertEqual(self.state["card"]["kind"], "practice")
        self.assertEqual(self.state["card"]["answer_kind"], "open")
        self.assertIsNone(self.state["card"]["theory"])
        self.assertNotIn(PRACTICE["question"]["reference"], str(self.state))
        self.action("answer", answer="Они меняются данными.")
        self.assertEqual(self.state["feedback"]["text"], UNCERTAIN["feedback"])
        self.assertEqual(self.state["topics"][0]["status"], "active")
        self.action("answer", answer="Сервер отправляет GET.")
        self.assertEqual(self.state["topics"][0]["status"], "active")
        self.action("answer", answer="Клиент отправляет запрос, сервер отдаёт список.")
        self.assertEqual(self.state["topics"][0]["status"], "active")
        self.action("next")
        self.assertEqual(self.state["card"]["prompt"], PRACTICE_AGAIN["question"]["prompt"])
        self.action("answer", answer="Клиент запрашивает /products, сервер возвращает товары.")
        self.assertEqual(self.state["topics"][0]["status"], "mastered")
        self.assertEqual(self.state["topics"][1]["status"], "active")
        self.assertIn(repair["theory"], self.client.get(self.url + "/notes.md").text)

    def test_open_question_and_choice_outputs(self):
        self.route(TOPICS[:1])
        self.tutor.results.extend([GUIDED | {"ready_for_practice": False}, CORRECT, CHOICE_CHECK, PRACTICE])
        self.action("next")
        self.action("next")
        self.assertEqual(self.state["card"]["answer_kind"], "open")
        self.assertNotIn(GUIDED["question"]["reference"], str(self.state))
        self.action("answer", answer="Сервер.")
        self.action("next")
        self.assertEqual(self.state["card"]["answer_kind"], "choice")
        self.assertNotIn("'correct_id'", str(self.state))
        self.assertNotIn(CHOICE_CHECK["question"]["reference"], str(self.state))
        correct = next(option["id"] for option in self.state["card"]["options"] if option["text"] == "Код состояния")
        self.action("answer", option_id=correct)
        self.assertEqual(self.state["feedback"]["text"], CHOICE_CHECK["question"]["reference"])
        self.action("next")
        self.assertEqual(self.state["card"]["kind"], "practice")

    def test_practice_context_is_preserved_in_grading_and_review(self):
        self.route(TOPICS[:1])
        self.tutor.results.extend([GUIDED, CORRECT, PRACTICE, CORRECT, CORRECT])
        self.action("next")
        self.action("next")
        self.action("answer", answer="Сервер.")
        self.action("next")
        self.action("answer", answer="Отправить GET /books и прочитать JSON.")
        self.assertEqual(self.tutor.calls[-1][2].get("исходные данные"), PRACTICE["context"])
        self.assertEqual(self.state["topics"][0]["status"], "mastered")
        with patch("services.learning.review.available", return_value=True):
            self.action("review_start", topic_id="t1")
        review_card = self.state["review"]["card"]
        self.assertEqual(review_card["context"], PRACTICE["context"])
        self.assertNotIn(PRACTICE["question"]["reference"], str(review_card))
        self.action("review_answer", item_id=review_card["id"], answer="Клиент запрашивает /books.")
        self.assertEqual(self.tutor.calls[-1][2].get("исходные данные"), PRACTICE["context"])

    def test_discovery_progress_survives_mode_changes(self):
        self.route(TOPICS[:2])
        self.tutor.results.extend([
            DISCOVERY, {"text": "Подумайте, кто хранит данные."}, CORRECT, PRACTICE, CORRECT, DISCOVERY,
            {"suitable": True, "prompt": "Должен ли клиент обрабатывать пустой список отдельно? Почему?"},
            {"text": "Пустой список тоже может быть корректным результатом."},
            {"text": "Мы различили формат успешного ответа и способ его показать."},
        ])
        self.action("set_mode", mode="discovery")
        self.assertIsNone(self.state["card"]["theory"])
        self.assertEqual(self.state["card"]["context"], DISCOVERY["context"])
        self.action("hint")
        hint = self.state["card"]["hints"][0]
        self.action("show_theory")
        self.assertEqual(self.state["mode"], "guided")
        self.assertEqual(self.state["card"]["theory"], DISCOVERY["theory"])
        self.assertEqual(self.state["card"]["hints"], [hint])
        self.action("answer", answer="Сервер.")
        self.action("set_mode", mode="discovery")
        practice = self.state["card"]
        self.assertEqual(practice["kind"], "practice")
        self.action("set_mode", mode="guided")
        self.assertEqual(self.state["card"], practice)
        self.assertEqual(self.state["topics"][0]["status"], "active")
        self.action("answer", answer="Клиент делает GET, сервер отдаёт список.")
        self.assertEqual(self.state["topics"][0]["status"], "mastered")
        self.action("set_mode", mode="discovery")
        active = self.state["card"]
        self.action("battle_start", topic_id="t1")
        self.action("battle_reply", answer="Это просто список без элементов.")
        self.action("battle_finish")
        self.assertEqual(self.state["card"], active)
        self.assertEqual(self.state["topics"][0]["status"], "mastered")
        self.assertIn(hint, str(self.state["transcript"]))
