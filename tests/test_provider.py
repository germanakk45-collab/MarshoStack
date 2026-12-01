import json
import os
import unittest
from unittest.mock import patch

import httpx

from pydantic import ValidationError

from schemas import ChoiceDraft, Hint, RouteDraft
from services.llm import ProviderError, Tutor


class ProviderContract(unittest.IsolatedAsyncioTestCase):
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
