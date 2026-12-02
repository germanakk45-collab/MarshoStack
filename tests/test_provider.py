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
from services.llm import ProviderError, Tutor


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

    async def test_gemini_openrouter_enforces_clarify_discriminator_with_string_enum(self):
        requests = []

        def responder(request):
            payload = json.loads(request.content)
            wire = payload["response_format"]["json_schema"]["schema"]
            branch, = wire["properties"]["turn"]["anyOf"]
            selector = branch["properties"]["kind"]
            requests.append(payload)
            # Google returned valid JSON with "question" under const, and "clarify" under enum.
            kind = "clarify" if selector.get("enum") == ["clarify"] else "question"
            content = {"turn": {"kind": kind, "text": "С чем вы уже знакомы?", "level": "unknown",
                                "question": None, "scope_id": None, "topics": None}}
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps(content, ensure_ascii=False)}}]})

        with patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                                     "MARSHO_LLM_MODEL": "google/gemini-3.1-flash-lite",
                                     "MARSHO_LLM_KEY": "test-not-a-secret"}):
            tutor = Tutor()
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            tutor.client = client
            result = await tutor.generate("probe", "Уточни исходный уровень.", schemas.ClarifyTurn, {})

        self.assertEqual(result.kind, "clarify")
        self.assertEqual(len(requests), 1)
        payload, = requests
        self.assertEqual(payload["provider"], {"require_parameters": True})
        self.assertEqual(payload["response_format"]["type"], "json_schema")
        self.assertIs(payload["response_format"]["json_schema"]["strict"], True)
        branch, = payload["response_format"]["json_schema"]["schema"]["properties"]["turn"]["anyOf"]
        self.assertEqual(branch["properties"]["kind"], {"type": "string", "enum": ["clarify"]})
        self.assertEqual(set(branch["required"]), {"kind", "text", "level", "question", "scope_id", "topics"})
        self.assertIs(branch["additionalProperties"], False)

    async def test_gemini_guided_avoids_nested_wire_limit_but_still_enforces_it_locally(self):
        requests = []

        def responder(request):
            payload = json.loads(request.content)
            requests.append(payload)
            wire = payload["response_format"]["json_schema"]["schema"]
            lines = wire["$defs"]["LessonSection"]["properties"]["lines"]
            if "maxItems" in lines:
                # The live Google endpoint rejected this nested bound before generation.
                return httpx.Response(400, json={"error": {"code": 400, "message": "Too many schema states"}})
            content = {"sections": [{"heading": "Пример",
                                     "lines": ["Пояснение."] * (161 if len(requests) == 1 else 1)}],
                       "context": None, "question": {"kind": "open", "prompt": "Почему?",
                                                      "reference": "Причина.", "options": []},
                       "ready_for_practice": True}
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps(content, ensure_ascii=False)}}]})

        with patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                                     "MARSHO_LLM_MODEL": "google/gemini-3.1-flash-lite",
                                     "MARSHO_LLM_KEY": "test-not-a-secret"}):
            tutor = Tutor()
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            tutor.client = client
            result = await tutor.generate("teacher", "Составь урок.", schemas.GuidedLessonDraft, {})

        self.assertEqual(result.theory, "## Пример\n\nПояснение.")
        self.assertEqual(len(requests), 2)
        wire = requests[0]["response_format"]["json_schema"]["schema"]
        self.assertEqual(wire["properties"]["sections"]["maxItems"], 12)
        section = wire["$defs"]["LessonSection"]
        self.assertEqual(set(section["required"]), {"heading", "lines"})
        self.assertEqual(section["properties"]["lines"]["minItems"], 1)

    async def test_gemini_practice_schema_does_not_offer_options_for_an_open_question(self):
        requests = []

        def responder(request):
            payload = json.loads(request.content)
            requests.append(payload)
            schema = payload["response_format"]["json_schema"]["schema"]
            fields = schema["$defs"]["QuestionDraft"]["properties"]
            question = {"kind": "open", "prompt": "Напишите вывод.", "reference": "Оцени рассуждение."}
            if "options" in fields or len(requests) == 1:
                # The live model sent this combination, which must be rejected even on the new wire schema.
                question["options"] = ["Один", "Два", "Три"]
            content = {"context": "Есть три результата.", "theory": None, "question": question,
                       "ready_for_practice": False}
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                "message": {"content": json.dumps(content, ensure_ascii=False)}}]})

        with patch.dict(os.environ, {"MARSHO_LLM_URL": "https://openrouter.ai/api/v1",
                                     "MARSHO_LLM_MODEL": "google/gemini-3.1-flash-lite",
                                     "MARSHO_LLM_KEY": "test-not-a-secret"}):
            tutor = Tutor()
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            tutor.client = client
            result = await tutor.generate("practice", "Предложи открытую практику.", schemas.LessonDraft, {})
        self.assertEqual(result.question.kind, "open")
        self.assertEqual(result.question.options, [])
        self.assertEqual(len(requests), 2)
        wire = requests[0]["response_format"]["json_schema"]["schema"]["$defs"]["QuestionDraft"]
        self.assertEqual(wire["properties"]["kind"], {"type": "string", "enum": ["open"]})
        self.assertEqual(set(wire["required"]), {"kind", "prompt", "reference"})
        self.assertIs(wire["additionalProperties"], False)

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
        fields = {"question": {"kind": "open", "prompt": "Как это работает?", "reference": "Оцени рассуждение."},
                  "ready_for_practice": True}

        def responder(request):
            payload = json.loads(request.content)
            requests.append(payload)
            properties = payload["response_format"]["json_schema"]["schema"]["properties"]
            if "sections" in properties:
                # The provider can return every individual string on a single line.
                content = fields | {"sections": [
                    {"heading": "Вывод на экран", "lines": ["`print` показывает значение.", "",
                                                          "```python", "print(2)", "```"]},
                    {"heading": "Разбор", "lines": ["В этом примере программа выведет число 2."]},
                ]}
            else:
                content = fields | {"theory": "## Вывод на экран `print` показывает значение. ## Разбор Пример."}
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
        self.assertEqual(lesson.theory, "## Вывод на экран\n\n`print` показывает значение.\n\n"
                         "```python\nprint(2)\n```\n\n## Разбор\n\nВ этом примере программа выведет число 2.")
        self.assertIsNone(lesson.context)
        self.assertEqual(lesson.question.prompt, "Как это работает?")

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
        sectioned = {"sections": [{"heading": "Начало", "lines": ["Пояснение с примером."]}],
                     "question": {"kind": "open", "prompt": "Почему?", "reference": "Проверка понимания."},
                     "ready_for_practice": True}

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
                content = sectioned | {"sections": []}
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
