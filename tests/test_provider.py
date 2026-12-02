import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from fastapi.testclient import TestClient
from pydantic import ValidationError

import schemas
from main import create_app
from schemas import ChoiceDraft, Hint, RouteDraft
from services import adaptive
from services.llm import ProviderError, Tutor


def textbook_wire():
    return {
        "title": "Вывод строк в Python",
        "sections": [
            {"purpose": "explanation", "heading": "Вызов функции",
             "lines": ["`print` выводит строку. Кавычки ограничивают текст и не выводятся."]},
            {"purpose": "worked_example", "heading": "Приветствие",
             "lines": ["```python", "print('Привет')", "```", "", "Результат: `Привет`."]},
            {"purpose": "worked_example", "heading": "Пробелы",
             "lines": ["```python", "print('А Б')", "```", "", "Результат: `А Б` — пробел внутри строки сохранён."]},
            {"purpose": "takeaway", "heading": "Что запомнить",
             "lines": ["Вывод содержит символы строки, а не её кавычки."]},
        ],
        "context": None, "ready_for_practice": True,
        "question": {"kind": "open", "prompt": "Что выведет print('Мир')?", "reference": "Мир.", "options": []},
    }


class ProviderContract(unittest.IsolatedAsyncioTestCase):
    async def test_upgrade_does_not_send_an_implicit_openai_key_to_openrouter(self):
        requests = []

        def responder(request):
            requests.append(request)
            return httpx.Response(200, json={
                "choices": [{"finish_reason": "stop", "message": {"content": '{"text":"Есть связь."}'}}],
            })

        with patch("services.llm.load_dotenv"), patch.dict(os.environ, {
            "MARSHO_LLM_MODEL": "gpt-test", "MARSHO_LLM_KEY": "test-not-a-secret",
        }, clear=True):
            tutor = Tutor()
        client = httpx.AsyncClient(transport=httpx.MockTransport(responder))
        with patch("services.llm.httpx.AsyncClient", return_value=client):
            await tutor.generate("practice", "Дай подсказку.", Hint, {})
        self.assertEqual(str(requests[0].url), "https://api.openai.com/v1/chat/completions")

    async def test_openrouter_requires_schema_and_handles_bad_results(self):
        requests = []
        valid = {"choices": [{"finish_reason": "stop", "message": {"content": '{"text":"Есть связь."}'}}]}
        with patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                                     "MARSHO_LLM_MODEL": "deepseek/deepseek-v3.2",
                                     "MARSHO_LLM_KEY": "test-not-a-secret"}):
            tutor = Tutor()

        async def generate(body):
            def responder(request):
                requests.append(request)
                return httpx.Response(200, json=body)

            client = httpx.AsyncClient(transport=httpx.MockTransport(responder))
            with patch("services.llm.httpx.AsyncClient", return_value=client):
                return await tutor.generate("practice", "Дай подсказку.", Hint, {})

        self.assertEqual((await generate(valid)).text, "Есть связь.")
        payload = json.loads(requests[0].content)
        self.assertEqual(payload.get("provider"), {"require_parameters": True})
        self.assertEqual(payload["response_format"]["type"], "json_schema")
        self.assertTrue(payload["response_format"]["json_schema"]["strict"])
        for invalid in (
            {"choices": [{"finish_reason": "length", "message": valid["choices"][0]["message"]}]},
            {"choices": [None]},
            {"choices": [{"finish_reason": "stop", "message": {"content": "{not-json"}}]},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ProviderError) as error:
                await generate(invalid)
            self.assertNotIn("test-not-a-secret", str(error.exception))

    def test_strict_schema_requires_nullable_fields_without_defaults(self):
        from services import llm

        schema = schemas.ProbeTurn.model_json_schema()
        self.assertTrue(hasattr(llm, "strict_output_schema"))
        result = llm.strict_output_schema(schema)
        self.assertEqual(set(result["required"]), set(result["properties"]))
        self.assertNotIn("default", result["properties"]["topics"])
        self.assertEqual(result["properties"]["topics"]["anyOf"][-1], {"type": "null"})
        for definition in result["$defs"].values():
            self.assertEqual(set(definition["required"]), set(definition["properties"]))

    async def test_openrouter_probe_schema_requires_a_question_for_the_probe_branch(self):
        requests = []
        expected = {"kind": "probe", "text": "Один вопрос.", "level": "experienced", "topics": None,
                    "question": {"kind": "open", "prompt": "Почему?", "reference": "Причина.", "options": []}}

        def responder(request):
            requests.append(request)
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps({"turn": expected}, ensure_ascii=False)}}]})

        with patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                                     "MARSHO_LLM_MODEL": "deepseek/deepseek-v3.2",
                                     "MARSHO_LLM_KEY": "test-not-a-secret"}):
            tutor = Tutor()
        client = httpx.AsyncClient(transport=httpx.MockTransport(responder))
        with patch("services.llm.httpx.AsyncClient", return_value=client):
            turn = await tutor.generate("probe", "Проверь понимание.", schemas.IntakeTurn, {})
        self.assertEqual(turn.question.prompt, "Почему?")
        body = json.loads(requests[0].content)["response_format"]["json_schema"]["schema"]
        variants = [item["properties"] for item in body["properties"]["turn"]["anyOf"]]
        self.assertEqual({variant["kind"]["const"] for variant in variants}, {"clarify", "probe"})
        probe = next(variant for variant in variants if variant["kind"]["const"] == "probe")
        self.assertEqual(probe["question"], {"$ref": "#/$defs/QuestionDraft"})

    def test_scoped_question_and_ready_branches_have_distinct_required_shapes(self):
        from services.llm import probe_output_schema

        schema = probe_output_schema(schemas.ScopedTurn.model_json_schema())
        branches = {item["properties"]["kind"]["const"]: item["properties"]
                    for item in schema["properties"]["turn"]["anyOf"]}
        self.assertEqual(branches["probe"]["scope_id"]["type"], "string")
        self.assertEqual(branches["probe"]["question"], {"$ref": "#/$defs/QuestionDraft"})
        self.assertEqual(branches["ready"]["scope_id"], {"type": "null"})
        self.assertEqual(branches["ready"]["question"], {"type": "null"})
        variants = {item["properties"]["kind"]["const"]: item["properties"]
                    for item in schema["$defs"]["QuestionDraft"]["anyOf"]}
        self.assertEqual(variants["open"]["options"]["maxItems"], 0)
        self.assertEqual(variants["choice"]["options"]["minItems"], 3)

    def test_probe_and_plan_shapes(self):
        self.assertTrue(hasattr(schemas, "ProbeTurn"), "Adaptive probe output schema is missing")
        parse = schemas.ProbeTurn.model_validate
        topics = [{"title": f"Тема {i}", "summary": "Проверим на примере.", "requires": [i-1] if i > 1 else []}
                  for i in range(1, 5)]
        for count in (1, 4):
            plan = parse({"kind": "plan", "text": "Маршрут.", "topics": topics[:count]})
            self.assertEqual(len(plan.topics), count)
        bad_plans = [
            [topics[0], topics[1] | {"title": topics[0]["title"].upper()}],
            [topics[0] | {"requires": [2]}, topics[1]],
            [topics[0], topics[1] | {"requires": [1, 1]}],
            [topics[0], topics[1] | {"requires": [True]}],
        ]
        for items in bad_plans:
            with self.subTest(items=items), self.assertRaises(ValidationError):
                parse({"kind": "plan", "text": "Маршрут.", "topics": items})
        with self.assertRaises(ValidationError):
            parse({"kind": "clarify", "text": "Что хотите уметь?", "question": {
                "kind": "open", "prompt": "Зачем?", "reference": "Оцени рассуждение.",
            }})

    def test_teaching_requires_a_json_boolean_for_progress(self):
        with self.assertRaises(ValidationError):
            schemas.LessonDraft.model_validate({
                "theory": "Проверим на примере.",
                "question": {"kind": "open", "prompt": "Зачем?", "reference": "Оцени рассуждение."},
                "ready_for_practice": "true",
            })

    def test_guided_lesson_rejects_an_unstructured_fragment(self):
        lesson = {"question": {"kind": "open", "prompt": "Зачем?", "reference": "Оцени рассуждение."},
                  "ready_for_practice": True}
        for fragment in ("Посмотрим на примере.", "## Теория\n\n### Пример",
                         "```python\n# comment\nprint(1)\n```"):
            with self.subTest(fragment=fragment), self.assertRaises(ValidationError):
                schemas.GuidedLessonDraft.model_validate(lesson | {"theory": fragment})
        parsed = schemas.GuidedLessonDraft.model_validate(
            lesson | {"theory": "## Как это работает\n\nРазбор начинается с наблюдения."},
        )
        self.assertIn("Разбор", parsed.theory)

    def test_guided_lesson_does_not_hide_later_sections_inside_an_unclosed_fence(self):
        lesson = {"theory": "## Теория\n\nПояснение.\n\n```python\nprint(2)\n\n## Разбор\n\nЕщё пояснение.",
                  "question": {"kind": "open", "prompt": "Зачем?", "reference": "Оцени рассуждение."},
                  "ready_for_practice": True}
        with self.assertRaisesRegex(ValidationError, "close all Markdown code blocks"):
            schemas.GuidedLessonDraft.model_validate(lesson)

    async def test_openrouter_guided_wire_does_not_depend_on_newlines_inside_strings(self):
        requests = []

        def responder(request):
            payload = json.loads(request.content)
            requests.append(payload)
            content = textbook_wire()
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps(content, ensure_ascii=False)}}]})

        with patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                                     "MARSHO_LLM_MODEL": "deepseek/deepseek-v3.2",
                                     "MARSHO_LLM_KEY": "test-not-a-secret"}):
            tutor = Tutor()
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            tutor.client = client
            lesson = await tutor.generate("teacher", "Составь урок.", schemas.GuidedLessonDraft, {})
        self.assertEqual(len(requests), 1)
        wire = requests[0]["response_format"]["json_schema"]
        self.assertTrue(wire["strict"])
        self.assertIn("title", wire["schema"]["required"])
        self.assertTrue(lesson.theory.startswith("# Вывод строк в Python\n\n## Вызов функции\n\n"))
        self.assertIn("```python\nprint('Привет')\n```\n\nРезультат: `Привет`.", lesson.theory)
        self.assertIn("```python\nprint('А Б')\n```\n\nРезультат: `А Б`", lesson.theory)
        self.assertTrue(lesson.theory.endswith("Вывод содержит символы строки, а не её кавычки."))
        self.assertIsNone(lesson.context)
        self.assertEqual(lesson.question.prompt, "Что выведет print('Мир')?")

    async def test_openrouter_corrects_invalid_content_once_without_echoing_it(self):
        requests = []
        results = iter(['{"unexpected":"PRIVATE_FIXTURE_NOT_FOR_LOG"}', '{"text":"Есть рабочая подсказка."}'])

        def responder(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": next(results)}}]})

        with patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                                     "MARSHO_LLM_MODEL": "deepseek/deepseek-v3.2",
                                     "MARSHO_LLM_KEY": "test-not-a-secret"}):
            tutor = Tutor()
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            tutor.client = client
            with self.assertLogs("uvicorn.error", "INFO") as logs:
                hint = await tutor.generate("practice", "Дай подсказку.", Hint, {})
        self.assertEqual(hint.text, "Есть рабочая подсказка.")
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0]["response_format"], requests[1]["response_format"])
        self.assertNotEqual(requests[0]["messages"][0]["content"], requests[1]["messages"][0]["content"])
        self.assertNotIn("PRIVATE_FIXTURE_NOT_FOR_LOG", repr(requests[1]) + "\n".join(logs.output))

    async def test_language_chapter_repairs_reused_example_and_preserves_pronunciation_table(self):
        examples = [
            {"purpose": "worked_example", "heading": "Представление",
             "lines": ["Говорю о себе: выбираю `am`. **I am Sam.** — Я Сэм."]},
            {"purpose": "worked_example", "heading": "Знакомство",
             "lines": ["Обращаюсь к собеседнику: выбираю `are`. **You are Kim.** — Ты Ким."]},
        ]
        sections = [{"purpose": "explanation", "heading": "Форма зависит от лица",
                     "lines": ["В настоящем времени форма связки `be` зависит от подлежащего.", "",
                               "| Форма | Произношение |", "| --- | --- |", "| am | /æm/ |", "| are | /ɑː/ |"]},
                    *examples, {"purpose": "takeaway", "heading": "Как выбрать форму",
                                "lines": ["Сначала определите лицо: после `I` ставят `am`, после `you` — `are`."]}]
        lesson = {"title": "Личные формы английского глагола be", "sections": sections, "context": None,
                  "question": {"kind": "open", "prompt": "Как представится Ник?", "reference": "I am Nick.",
                               "options": []}, "ready_for_practice": True}
        repeated = [sections[0], examples[0], examples[1] | {"lines": examples[0]["lines"]}, sections[-1]]
        replies = iter([lesson | {"sections": repeated}, lesson])

        def responder(request):
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps(next(replies), ensure_ascii=False)}}]})

        with patch("services.llm.load_dotenv"), patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                "MARSHO_LLM_MODEL": "test", "MARSHO_LLM_KEY": "fixture"}, clear=True):
            tutor = Tutor()
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            tutor.client = client
            result = await tutor.generate("teacher", "Составь главу.", schemas.GuidedLessonDraft, {})
        self.assertIn("| Форма | Произношение |\n| --- | --- |\n| am | /æm/ |\n| are | /ɑː/ |", result.theory)
        self.assertIn("**I am Sam.** — Я Сэм.", result.theory)
        self.assertIn("**You are Kim.** — Ты Ким.", result.theory)

    def test_context_exercise_rejects_explicit_giveaways_in_either_visible_field(self):
        for field, text, reference in (
            ("context", "Starting count is 4. The result is 6.", "6"),
            ("prompt", "How many are left? Answer: **six**.", "six"),
            ("context", "Сначала было четыре. Результат равен 6.", "6"),
            ("context", "Начальное число — 4.\n**Ответ:** `6`.", "6"),
            ("prompt", "How many are left (answer: 6)?", "6"),
            ("prompt", "Назови число. Правильный ответ — «шесть».", "шесть"),
            ("context", "At the meeting Sam says: “Good morning, Anna!”", "Good morning, Anna!"),
            ("prompt", "Объясни, почему здесь «ДОБРОЕ   УТРО».", "Доброе утро."),
        ):
            with self.subTest(field=field, text=text), self.assertRaises(ValidationError):
                schemas.ContextExerciseOutput.model_validate(
                    {"context": "Прочитай условие.", "prompt": "Как решить?", "reference": reference, field: text})

    def test_context_exercise_accepts_common_tokens_in_givens(self):
        for context, prompt, reference in (
            ("Starting count is 6. Double it, then halve it.", "What is the result?", "6"),
            ("The stored result is 16. Subtract ten.", "What is the new result?", "6"),
            ("The previous result is 6. Multiply it by one.", "What is the new result?", "6"),
            ("Result: 6.5 before rounding.", "Round down to an integer.", "6"),
            ("Result: -6 before removing the sign.", "Give its absolute value.", "6"),
            ("Исходный результат: 6.5. Округли вниз.", "Чему равен результат?", "6"),
            ("Anna says hello. It is morning.", "How do you greet Anna?", "Good morning, Anna!"),
            ("Даны слова «ты» и «вы».", "Выбери вежливое обращение.", "вы"),
        ):
            with self.subTest(context=context):
                draft = schemas.ContextExerciseOutput(context=context, prompt=prompt, reference=reference).to_draft()
                self.assertEqual(draft.question.reference, reference)

    async def test_openrouter_repairs_context_giveaway_or_reports_why_it_cannot_be_used(self):
        good = {"context": "Starting count is 4. Add 2.", "prompt": "What is the new count?", "reference": "6"}
        bad = good | {"context": "Starting count is 4. The result is 6."}
        replies = iter([bad, good, bad, bad])
        requests = []

        def responder(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps(next(replies))}}]})

        with patch("services.llm.load_dotenv"), patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                "MARSHO_LLM_MODEL": "test", "MARSHO_LLM_KEY": "fixture"}, clear=True):
            tutor = Tutor()
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            tutor.client = client
            topic = {"id": "t1", "learning": {"guided_theory": "Addition increases a count."}}
            state = {"transcript": []}
            result = await adaptive.lesson(tutor, state, topic, stage="context", mode="guided")
            self.assertEqual(result.context, good["context"])
            with self.assertRaisesRegex(ProviderError, "раскры"):
                await adaptive.lesson(tutor, state, topic, stage="context", mode="guided")
        self.assertEqual(len(requests), 4)
        repair = requests[1]["messages"][0]["content"].removeprefix(requests[0]["messages"][0]["content"])
        self.assertIn("reference", repair)
        self.assertNotIn(bad["context"], repair)

    async def test_context_exercise_uses_only_delivered_theory_and_repairs_a_missing_scenario(self):
        body = {"context": "На табло нужно показать название «Север».", "prompt": "Какую строку напишете?",
                "reference": "print('Север'); допустимы двойные кавычки."}
        requests = []

        def responder(request):
            requests.append(json.loads(request.content))
            result = body if len(requests) > 1 else body | {"context": ""}
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps(result, ensure_ascii=False)}}]})

        delivered = "## Вывод строк\n\n`print('Мир')` выводит слово Мир без кавычек."
        topic = {"id": "t1", "title": "Вывод строк", "summary": "FUTURE_SCOPE", "material": None,
                 "learning": {"guided_theory": delivered, "material": [], "attempts": []}}
        previous = "Что появится на экране?"
        state = {"goal": "UNTAUGHT_GOAL", "topics": [topic], "clarifications": [], "observations": [],
                 "transcript": [{"kind": "message", "role": "user", "text": "OFF_TOPIC"},
                                {"kind": "card", "card": {"topic_id": "t1", "prompt": previous, "theory": None,
                                                         "context": "PREVIOUS_CASE"}}]}
        with patch("services.llm.load_dotenv"), patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                "MARSHO_LLM_MODEL": "test", "MARSHO_LLM_KEY": "fixture"}, clear=True):
            tutor = Tutor()
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            tutor.client = client
            draft = await adaptive.lesson(tutor, state, topic, stage="context", mode="guided")
            self.assertEqual(len(requests), 2)
            self.assertIsInstance(draft, schemas.LessonDraft)
            self.assertIsNone(draft.theory)
            self.assertEqual(draft.context, body["context"])
            self.assertEqual((draft.question.kind, draft.question.reference), ("open", body["reference"]))
            self.assertEqual(draft.question.prompt, body["prompt"])
            data = requests[0]["messages"][1]["content"]
            self.assertIn(delivered, json.loads(data).values())
            self.assertIn(previous, data)
            for unrelated in ("FUTURE_SCOPE", "UNTAUGHT_GOAL", "OFF_TOPIC", "PREVIOUS_CASE"):
                self.assertNotIn(unrelated, data)
            self.assertEqual(requests[0]["response_format"], requests[1]["response_format"])
            state["transcript"][-1]["card"]["prompt"] = body["prompt"]
            with self.assertRaisesRegex(ProviderError, "повторила"):
                await adaptive.lesson(tutor, state, topic, stage="context", mode="guided")
            topic["learning"]["guided_theory"] = None
            with self.assertRaises(ProviderError):
                await adaptive.lesson(tutor, state, topic, stage="context", mode="guided")
            self.assertEqual(len(requests), 3)

    async def test_openrouter_does_not_retry_limited_or_incomplete_transport_results(self):
        replies = [
            (429, {"error": {"message": "rate limited"}}, 1),
            (503, {"error": {"message": "service unavailable"}}, 1),
            (200, {"choices": [{"finish_reason": "length", "message": {"content": '{"text":'}}]}, 1),
            (200, {"choices": [{"finish_reason": "stop", "message": {"content": '{"text":'}}]}, 2),
        ]
        with patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                                     "MARSHO_LLM_MODEL": "deepseek/deepseek-v3.2",
                                     "MARSHO_LLM_KEY": "test-not-a-secret"}):
            tutor = Tutor()
        for status, body, expected in replies:
            calls = []

            def responder(request):
                calls.append(request)
                return httpx.Response(status, json=body)

            with self.subTest(status=status, expected=expected):
                async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
                    tutor.client = client
                    with self.assertRaises(ProviderError):
                        await tutor.generate("practice", "Дай подсказку.", Hint, {})
                self.assertEqual(len(calls), expected)

    async def test_exhausted_guided_repair_keeps_the_plan_and_commits_one_lesson_on_recovery(self):
        requests = []
        sectioned = textbook_wire()

        def responder(request):
            name = json.loads(request.content)["response_format"]["json_schema"]["name"]
            requests.append(name)
            if name == "LearnerProfile":
                content = {"claimed": [], "difficulties": [], "unfamiliar": [], "goals": []}
            elif name == "BeginnerTurn":
                content = {"turn": {"kind": "plan", "text": "Есть маршрут.", "topics": [
                    {"title": "Первый шаг", "summary": "Понятие и применение.", "requires": []},
                ]}}
            elif requests.count("GuidedLessonDraft") <= 2:
                # Schema-shaped but missing the second worked example.
                content = sectioned | {"sections": [sectioned["sections"][i] for i in (0, 1, 3)]}
            else:
                content = sectioned
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps(content, ensure_ascii=False)}}]})

        with patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                                     "MARSHO_LLM_MODEL": "deepseek/deepseek-v3.2",
                                     "MARSHO_LLM_KEY": "test-not-a-secret"}):
            tutor = Tutor()
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            tutor.client = client
            with tempfile.TemporaryDirectory() as directory:
                with TestClient(create_app(Path(directory) / "repair.sqlite3", tutor), base_url="http://localhost") as app:
                    created = app.post("/api/lessons", json={"source": "live", "goal": "Ничего не знаю о немецком."})
                    self.assertEqual(created.status_code, 201, created.text)
                    path = f"/api/lessons/{created.json()['id']}"
                    begin = {"kind": "next", "revision": 0, "request_id": str(uuid4())}
                    before = app.post(path + "/actions", json=begin).json()
                    next_step = {"kind": "next", "revision": before["revision"], "request_id": str(uuid4())}
                    self.assertEqual(app.post(path + "/actions", json=next_step).status_code, 503)
                    self.assertEqual(app.get(path).json(), before)
                    self.assertEqual(requests.count("GuidedLessonDraft"), 2)

                    next_step["request_id"] = str(uuid4())
                    recovered = app.post(path + "/actions", json=next_step)
                    self.assertEqual(recovered.status_code, 200, recovered.text)
                    self.assertEqual(recovered.json()["revision"], before["revision"] + 1)
                    self.assertEqual(recovered.json()["next_step"], "check")
                    self.assertEqual(sum(event.get("channel") == "lesson" for event in recovered.json()["transcript"]), 1)
                    self.assertEqual(app.post(path + "/actions", json=next_step).json(), recovered.json())
                    self.assertEqual(requests.count("GuidedLessonDraft"), 3)

    def test_adaptive_question_shape(self):
        self.assertTrue(hasattr(schemas, "QuestionDraft"), "Adaptive question output schema is missing")
        parse = schemas.QuestionDraft.model_validate
        fields = {"prompt": "Как это работает?", "reference": "Проверим объяснение."}
        self.assertEqual(parse(fields | {"kind": "open"}).kind, "open")
        self.assertEqual(parse(fields | {"kind": "choice", "options": ["А", "Б", "В"]}).options[0], "А")
        for bad in ({"kind": "open", "options": ["А"]}, {"kind": "choice", "options": ["А", "а", "В"]}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                parse(fields | bad)

    async def test_real_gateway_validates_the_openai_compatible_contract(self):
        requests = []

        def responder(request):
            requests.append(request)
            return httpx.Response(200, json={
                "choices": [{"finish_reason": "stop", "message": {"content": '{"text":"Сравните размеры долей."}'}}]
            })

        client = httpx.AsyncClient(transport=httpx.MockTransport(responder))
        with patch.dict(os.environ, {"MARSHO_LLM_URL": "http://127.0.0.1:8091/v1",
                                     "MARSHO_LLM_MODEL": "test", "MARSHO_LLM_KEY": ""}):
            tutor = Tutor()
        with patch("services.llm.httpx.AsyncClient", return_value=client):
            hint = await tutor.generate("practice", "Дай подсказку.", Hint, {"задача": "Дроби"})
        self.assertEqual(hint.text, "Сравните размеры долей.")
        self.assertEqual(str(requests[0].url), "http://127.0.0.1:8091/v1/chat/completions")
        payload = json.loads(requests[0].content)
        self.assertEqual(payload["response_format"]["type"], "json_schema")
        self.assertEqual(payload["model"], "test")
        self.assertNotIn("Authorization", requests[0].headers)

    async def test_remote_plain_http_is_refused(self):
        with patch.dict(os.environ, {"MARSHO_LLM_URL": "http://example.test/v1",
                                     "MARSHO_LLM_MODEL": "test", "MARSHO_LLM_KEY": "test-not-a-secret"}):
            tutor = Tutor()
        with self.assertRaises(ProviderError):
            await tutor.generate("practice", "Дай подсказку.", Hint, {})

    def test_compact_drafts_keep_server_side_validation(self):
        question = ChoiceDraft(prompt="Вопрос?", correct_answer="2", distractor_one="3",
                               distractor_two="4", explanation="Ответ — 2.").question()
        self.assertEqual(question.options[0].id, question.correct_id)
        route = RouteDraft(assessment="Диагностика завершена.", first_title="Основа",
                           first_summary="Разберём доли.", second_title="Применение",
                           second_summary="Сравним доли.", second_requires_first=True)
        self.assertEqual(route.plan().topics[1].requires, [1])
        with self.assertRaises(ValidationError):
            route.model_copy(update={"second_title": route.first_title}).plan()
