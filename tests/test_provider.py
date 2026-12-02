import json
import os
import unittest
from unittest.mock import patch

import httpx

from pydantic import ValidationError

import schemas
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
