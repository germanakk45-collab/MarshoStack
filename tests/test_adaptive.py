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

    async def generate(self, role, instruction, schema, context):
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

    def test_long_goals_and_messages_survive_the_api_and_storage(self):
        long_text = ("代码🐍\n\t" * 2800).strip()
        self.tutor.results.extend([{"kind": "clarify", "text": "Что хотите уметь?"},
                                   {"kind": "clarify", "text": "Где хотите это применить?"}])
        self.start(long_text)
        self.assertEqual(self.state["goal"], long_text)
        self.assertLessEqual(len(self.state["title"]), 180)
        self.action("next")
        self.action("clarify", answer=long_text)
        self.assertEqual(self.client.get(self.url).json()["transcript"][-2]["text"], long_text)
        self.action("clarify", expect=422, answer="я" * 20001)

    def test_self_report_cannot_produce_a_map_before_diagnosis(self):
        self.tutor.results.extend([{"kind": "plan", "text": "Рано публиковать.", "topics": TOPICS}, OPEN_PROBE])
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

    def test_open_diagnostic_assesses_and_advances_in_one_model_call(self):
        self.start("Я знаю Python. Хочу научиться обрабатывать файлы.")
        self.tutor.results.append(OPEN_PROBE)
        self.action("next")
        self.tutor.results.append({"kind": "plan", "text": "Вы показали порядок действий.", "topics": TOPICS,
                                   "diagnostic_assessment": CORRECT})
        self.action("answer", answer="Открыть файл через with и прочитать его.")
        self.assertEqual(self.state["phase"], "plan")
        self.assertEqual(len(self.tutor.calls), 2)
        self.assertEqual(self.tutor.calls[-1][2]["оцениваемый ответ"]["ответ"], "Открыть файл через with и прочитать его.")
        self.assertIn("правильный вариант первым", self.tutor.instructions[-1])

    def test_repeated_unknown_answers_stop_escalating(self):
        self.start("Я знаю немного Python и хочу научиться писать программы.")
        second = OPEN_PROBE | {"question": OPEN_PROBE["question"] | {"prompt": "Как хранить одно значение?"}}
        self.tutor.results.extend([OPEN_PROBE, second, {"kind": "plan", "text": "Начнём с опоры.", "topics": TOPICS}])
        self.action("next")
        self.action("unknown")
        self.action("unknown")
        self.assertEqual(self.tutor.calls[-1][1], "PlanOnlyTurn")
        self.assertEqual(self.state["phase"], "plan")
        self.assertIsNone(self.state["card"])

    def test_probe_uses_evidence_without_fixed_count(self):
        goal = "Я знаю Python, функции и классы. Хочу изучить FastAPI"
        for count in (1, 3):
            with self.subTest(count=count):
                probes = [OPEN_PROBE | {"question": OPEN_PROBE["question"] | {"prompt": f"Вопрос {i}?"}}
                          for i in range(count)]
                self.tutor.results[:] = probes[:2]
                uncertain = {"diagnostic_assessment": {"outcome": "uncertain", "feedback": "Нужны подробности."}}
                for later_probe in probes[2:]:
                    self.tutor.results.append(later_probe | uncertain)
                self.tutor.results.append({"kind": "plan", "text": "Начнём с HTTP.", "topics": TOPICS} |
                                          (uncertain if count > 1 else {}))
                self.start(goal)
                self.action("next")
                for n in range(count):
                    self.assertEqual(self.state["phase"], "diagnosis")
                    self.action("unknown" if n == 0 else "answer", **({} if n == 0 else {"answer": "Через HTTP"}))
                self.assertEqual(self.state["phase"], "plan")
                self.assertEqual([topic["title"] for topic in self.state["topics"]], [t["title"] for t in TOPICS])
                self.assertEqual(self.state["topics"][2]["requires"], ["t2"])
                self.assertEqual(self.state["transcript"][-1]["kind"], "plan")
                with Session(self.client.app.state.learning.db.engine) as session:
                    evidence = session.get(Lesson, self.state["id"]).state["observations"]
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
        self.tutor.results.extend([OPEN_PROBE, {"kind": "plan", "text": "Начнём с HTTP.", "topics": TOPICS}])
        self.start("Хочу понять HTTP на примерах.")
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
        self.tutor.results.extend([OPEN_PROBE, {"kind": "plan", "text": "Начнём с HTTP.", "topics": topics}])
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
        self.assertEqual([call[1] for call in self.tutor.calls], ["IntakeTurn", "BeginnerTurn"])
        self.assertIsNone(self.state["card"])
        self.assertEqual(self.state["phase"], "plan")

    def test_beginner_statement_during_diagnosis_is_not_graded(self):
        for incoming in ("answer", "ask"):
            with self.subTest(incoming=incoming):
                self.tutor.results.extend([
                    OPEN_PROBE, {"kind": "plan", "text": "Начнём с основ.", "topics": TOPICS},
                ])
                self.start("Хочу научиться программировать")
                self.action("next")
                self.action(incoming, answer="Я абсолютный новичок.")
                self.assertEqual(self.tutor.calls[-1][1], "BeginnerTurn")
                self.assertEqual(self.state["phase"], "plan")
                self.assertIsNone(self.state["card"])

    def test_experience_keeps_diagnostics_without_retesting_known_prerequisites(self):
        goal = "Я знаю HTML и CSS, хочу изучить JavaScript"
        self.tutor.results.extend([
            OPEN_PROBE | {"question": OPEN_PROBE["question"] | {
                "prompt": "Как можно обработать нажатие кнопки на странице?"}},
            {"kind": "plan", "text": "Перейдём к поведению страницы.", "topics": [
                {"title": "События JavaScript", "summary": "Реакция на нажатие.", "requires": []}]},
        ])
        self.start(goal)
        self.action("next")
        self.assertEqual(self.state["phase"], "diagnosis")
        self.assertEqual(self.tutor.calls[-1][2]["цель"], goal)
        self.action("unknown")
        self.assertEqual([topic["title"] for topic in self.state["topics"]], ["События JavaScript"])

    def test_building_a_project_from_scratch_is_not_a_beginner_declaration(self):
        for goal in ("Я знаю Python, хочу написать API с нуля", "Python не с нуля"):
            with self.subTest(goal=goal):
                self.tutor.results.append(OPEN_PROBE)
                self.start(goal)
                self.action("next")
                self.assertEqual(self.state["phase"], "diagnosis")

    def test_not_knowing_the_application_does_not_override_subject_experience(self):
        self.tutor.results.append(OPEN_PROBE)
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
