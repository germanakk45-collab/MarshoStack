import json
import os
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx

from schemas import Action
from services import course_requests
from services.learning import LearningError
from services.llm import ProviderError, Tutor


class FixtureTutor:
    def __init__(self, *outputs):
        self.outputs = iter(outputs)
        self.contexts = []

    async def generate(self, role, instruction, schema, context):
        self.contexts.append(json.dumps(context, ensure_ascii=False))
        return schema.model_validate(next(self.outputs))


def action(kind, answer, topic_id=None, item_id=None):
    return SimpleNamespace(kind=kind, answer=answer, topic_id=topic_id, item_id=item_id)


def topic(key, title, **fields):
    return dict(id=key, title=title, summary=title, requires=[], material=None) | fields


def lesson():
    return {
        "course_id": "spanish", "goal": "private intake", "phase": "learning", "current": "t2",
        "topics": [topic("t1", "Заказ", material={"theory": "Прочитанный урок"}),
                   topic("t2", "Размер порции", learning={"stage": "practice", "material": ["Маленькая порция"],
                                                         "attempts": []}),
                   topic("t3", "Unseen prerequisite")],
        "card": {"id": "practice", "kind": "practice", "topic_id": "t2", "main_practice": True,
                 "mode": "discovery", "question": {"prompt": "Закажите салат", "reference": "hidden card key",
                                                   "options": [], "kind": "open"},
                 "hints": [], "context": "В кафе", "theory": "hidden theory"},
        "transcript": [{"kind": "message", "role": "learner", "text": "private intake"},
                       {"kind": "message", "role": "learner", "channel": "mentor", "text": "Без сыра"}],
    }


EXAMPLE = dict(kind="example", title="Другой заказ", body="*Una sopa pequeña.*\n\nРазмер идёт после блюда.",
               prompt=None, reference=None)
EXERCISE = dict(kind="exercise", title="Две порции", body="У вас два гостя с разными заказами.",
                prompt="Что сказать официанту?", reference="private exercise rubric")


class CourseRequests(unittest.IsolatedAsyncioTestCase):
    async def test_adds_blocks_without_replacing_prior_material_or_disclosing_keys(self):
        state = lesson()
        tutor = FixtureTutor({"blocks": [EXAMPLE]}, {"blocks": [EXAMPLE, EXERCISE]})
        await course_requests.handle(tutor, state, action("ask", "Покажи пример"))
        first = deepcopy(state["learning_blocks"][0])
        await course_requests.handle(tutor, state, action("ask", "Дай задачу посложнее по этому примеру"))
        self.assertEqual(len(state["learning_blocks"]), 2)
        self.assertEqual(first, state["learning_blocks"][0])
        exercise = state["learning_blocks"][1]
        self.assertNotEqual(UUID(first["id"]), UUID(exercise["id"]))
        self.assertEqual(exercise["topic_id"], "t2")
        self.assertFalse(exercise["resolved"])
        self.assertIn(EXERCISE["prompt"], state["_reply"])
        self.assertNotIn(EXERCISE["reference"], state["_reply"])
        for value in ("Размер порции", "В кафе", "Закажите салат", "Маленькая порция", "Без сыра",
                      EXAMPLE["title"], "посложнее", "practice"):
            self.assertIn(value, tutor.contexts[-1])
        for private in ("private intake", "hidden card key", "hidden theory"):
            self.assertNotIn(private, tutor.contexts[-1])
        self.assertTrue(state["card"]["coached"])

    async def test_revisit_uses_selected_material_without_moving_current_topic(self):
        state = lesson()
        tutor = FixtureTutor({"blocks": [EXAMPLE]})
        await course_requests.handle(tutor, state, action("ask", "Повторим заказ", topic_id="t1"))
        self.assertEqual(state["learning_blocks"][0]["topic_id"], "t1")
        self.assertEqual(state["current"], "t2")
        self.assertIn("Прочитанный урок", tutor.contexts[0])
        self.assertNotIn("Закажите салат", tutor.contexts[0])
        self.assertNotIn("coached", state["card"])

    async def test_unavailable_target_explains_the_current_step_locally(self):
        state = lesson()
        for invalid in ("t3", "bogus"):
            await course_requests.handle(FixtureTutor(), state, action("ask", "Повтори тему", topic_id=invalid))
            block = state["learning_blocks"][-1]
            self.assertEqual((block["kind"], block["topic_id"]), ("route", "t2"))
            self.assertIn("практик", state["_reply"].casefold())
            self.assertNotIn("Unseen prerequisite", state["_reply"])

    async def test_previous_chapter_uses_saved_lesson_once_without_leaving_current_card(self):
        state = lesson()
        state["topics"].insert(0, topic("t0", "Приветствие", material={"theory": "Более ранняя глава"}))
        before = deepcopy(state)
        for _ in range(2):
            await course_requests.handle(FixtureTutor(), state, action("ask", "Хочу повторить предыдущую тему"))
            self.assertEqual(len(state["learning_blocks"]), 1)
            block = state["learning_blocks"][0]
            self.assertEqual((block["kind"], block["topic_id"], block["body"]),
                             ("explanation", "t1", "Прочитанный урок"))
            self.assertIn("Прочитанный урок", state["_reply"])
        for key in ("current", "phase", "card", "topics", "transcript"):
            self.assertEqual(state[key], before[key])

    async def test_first_chapter_has_no_previous_chapter_to_unlock(self):
        state = lesson()
        state.update(current="t1", card=None)
        state["topics"][0]["material"] = None
        await course_requests.handle(FixtureTutor(), state, action("ask", "Хочу повторить предыдущую тему"))
        self.assertEqual(state["learning_blocks"][0]["kind"], "route")
        self.assertEqual(state["current"], "t1")
        self.assertIn("перв", state["_reply"].casefold())

    async def test_polite_local_revisit_keeps_focus_for_player_followup_after_reload(self):
        state = lesson()
        await course_requests.handle(FixtureTutor(), state, action("ask", "Можно повторить предыдущую главу?", "t2"))
        self.assertIn("Прочитанный урок", state["_reply"])
        state = json.loads(json.dumps(state))
        tutor = FixtureTutor({"blocks": [EXERCISE]})
        # The player includes the displayed main card's topic on each ask.
        await course_requests.handle(tutor, state, action("ask", "дай упражнение по этой главе", "t2"))
        self.assertEqual(state["learning_blocks"][-1]["topic_id"], "t1")
        ctx = json.loads(tutor.contexts[-1])
        self.assertEqual(ctx["visible_lesson"], "Прочитанный урок")
        self.assertIsNone(ctx["card"])
        self.assertEqual(state["current"], "t2")
        self.assertNotIn("coached", state["card"])

    async def test_direct_requests_to_show_or_reopen_last_chapter_need_no_provider(self):
        for request in ("Покажите предыдущую главу, пожалуйста.", "Можно ли открыть прошлую тему?",
                        "Давайте вернёмся к прошлой главе."):
            with self.subTest(request=request):
                state = lesson()
                await course_requests.handle(FixtureTutor(), state, action("ask", request))
                self.assertIn("Прочитанный урок", state["_reply"])

    async def test_new_material_on_previous_chapter_uses_model_and_explicit_selection_can_change_focus(self):
        state = lesson()
        state["topics"].insert(0, topic("t0", "Приветствие", material={"theory": "¡Hola!"}))
        tutor = FixtureTutor(*[{"blocks": [EXAMPLE]} for _ in range(3)])
        await course_requests.handle(tutor, state, action("ask", "Можно повторить предыдущую главу на новом примере?"))
        await course_requests.handle(tutor, state, action("ask", "Дай другой пример по этой теме", "t0"))
        await course_requests.handle(tutor, state, action("ask", "А теперь пример по этой главе"))
        self.assertEqual([json.loads(payload)["visible_lesson"] for payload in tutor.contexts],
                         ["Прочитанный урок", "¡Hola!", "¡Hola!"])

    async def test_equal_prompts_keep_distinct_contexts_and_grading_keys(self):
        state = lesson()
        base = EXERCISE | {"body": "Удвойте 4.", "prompt": "Каков результат?", "reference": "8"}
        other = base | {"body": "Удвойте 8.", "reference": "16"}
        variants = [base, other, other | {"body": "Найдите сумму 8 и 8."},
                    other | {"reference": "Шестнадцать"}, other]
        tutor = FixtureTutor(*[{"blocks": [v]} for v in variants],
                             {"outcome": "correct", "feedback": "Удвоение верно."})
        for _ in variants:
            await course_requests.handle(tutor, state, action("ask", "Ещё задача на удвоение"))
        blocks = state["learning_blocks"]
        self.assertEqual([(b["body"], b["reference"]) for b in blocks],
                         [(v["body"], v["reference"]) for v in variants[:-1]])
        await course_requests.handle(tutor, state, action("block_answer", "16", item_id=blocks[1]["id"]))
        self.assertEqual(json.loads(tutor.contexts[-1])["reference"], "16")
        self.assertEqual([b["resolved"] for b in blocks], [False, True, False, False])
        self.assertEqual(state["current"], "t2")
        self.assertIsNone(state["topics"][1]["material"])

    async def test_battle_question_sees_opening_and_latest_exchange_without_hidden_main_card(self):
        state = lesson()
        messages = [{"role": "tutor", "text": "Тезис о вежливости"}]
        for i in range(6):
            messages.extend([{"role": "learner", "text": f"Довод {i}"}, {"role": "tutor", "text": f"Возражение {i}"}])
        state["battle"] = {"open": True, "topic_id": "t1", "messages": messages, "summary": None}
        tutor = FixtureTutor({"blocks": [EXAMPLE]})
        await course_requests.handle(tutor, state, action("ask", "Как последний контраргумент связан с тезисом?"))
        ctx = json.loads(tutor.contexts[0])
        self.assertEqual(ctx["topic_id"], "t1")
        for text in ("Тезис о вежливости", "Довод 5", "Возражение 5"):
            self.assertIn(text, tutor.contexts[0])
        self.assertNotIn("Закажите салат", tutor.contexts[0])
        self.assertEqual(state["battle"]["messages"], messages)

    async def test_active_review_question_uses_visible_review_card_without_sending_the_key(self):
        state = lesson()
        state["review_card"] = {"id": "review", "kind": "review", "topic_id": "t1", "context": "В ресторане",
                                "question": {"kind": "open", "prompt": "Попросите меню", "reference": "review key",
                                             "correct_id": None, "options": []}, "hints": [], "answers": ["extra key"]}
        tutor = FixtureTutor({"blocks": [EXAMPLE]})
        await course_requests.handle(tutor, state, action("ask", "Поясните эту карточку"))
        self.assertEqual(json.loads(tutor.contexts[0])["topic_id"], "t1")
        for visible in ("Попросите меню", "В ресторане"):
            self.assertIn(visible, tutor.contexts[0])
        for hidden in ("review key", "extra key", "Закажите салат"):
            self.assertNotIn(hidden, tutor.contexts[0])

    async def test_next_chapter_preserves_mastery_gate_without_a_model_call(self):
        state = lesson()
        previous = deepcopy(state)
        await course_requests.handle(FixtureTutor(), state, action("ask", "Перейдём к следующей главе"))
        self.assertEqual(state["learning_blocks"][-1]["kind"], "route")
        self.assertEqual(state["current"], previous["current"])
        self.assertEqual(state["topics"], previous["topics"])
        self.assertEqual(state["card"], previous["card"])
        self.assertNotIn("Unseen prerequisite", state["_reply"])

    async def test_pre_route_requests_show_phase_specific_next_step_without_intake_or_key(self):
        for phase, next_step in (("intro", "нач"), ("clarify", "уточн"), ("diagnosis", "вопрос")):
            with self.subTest(phase=phase):
                state = lesson()
                state.update(phase=phase, current=None, topics=[])
                state["card"] = ({"kind": "diagnostic", "question": {"reference": "hidden diagnostic key"}}
                                 if phase == "diagnosis" else None)
                await course_requests.handle(FixtureTutor(), state, action("ask", "Покажи пример"))
                block = state["learning_blocks"][0]
                self.assertEqual((block["kind"], block["topic_id"]), ("route", None))
                self.assertIn(next_step, block["body"].casefold())
                self.assertNotIn("private intake", state["_reply"])
                self.assertNotIn("hidden diagnostic key", state["_reply"])
                self.assertEqual(state["phase"], phase)

    async def test_ai_receives_route_and_only_the_selected_topics_recent_public_attempts(self):
        state = lesson()
        state["topics"][2]["starter"] = {"lesson": "sealed chapter"}
        state["topics"][0]["learning"] = {"attempts": [
            {"вопрос": "Что заказать?", "ответ": "Ensalada", "результат": "incorrect",
             "пояснение": "hidden exemplar", "reference": "hidden key"},
        ]}
        state["topics"][1]["learning"]["attempts"] = [{"ответ": "different topic attempt"}]
        tutor = FixtureTutor({"blocks": [EXAMPLE]})
        await course_requests.handle(tutor, state, action("ask", "Разбери мою прошлую попытку", topic_id="t1"))
        context = json.loads(tutor.contexts[0])
        self.assertEqual(context["topic_id"], "t1")
        self.assertEqual([(t["title"], t["status"]) for t in context["route"]],
                         [("Заказ", "mastered"), ("Размер порции", "active"), ("Unseen prerequisite", "unseen")])
        self.assertEqual(context["progress"]["recent_attempts"],
                         [{"prompt": "Что заказать?", "answer": "Ensalada", "outcome": "incorrect"}])
        for private in ("sealed chapter", "hidden exemplar", "hidden key", "private intake", "different topic attempt"):
            self.assertNotIn(private, tutor.contexts[0])

    async def test_only_stored_open_exercises_are_graded_and_never_award_mastery(self):
        state = lesson()
        tutor = FixtureTutor({"blocks": [EXERCISE]},
                             {"outcome": "incorrect", "feedback": "Уточните размер для второго гостя."},
                             {"outcome": "correct", "feedback": "Оба размера названы."})
        await course_requests.handle(tutor, state, action("ask", "Ещё задача"))
        block = state["learning_blocks"][0]
        topics, card = deepcopy(state["topics"]), deepcopy(state["card"])
        for key in (str(uuid4()), state["card"]["id"]):
            with self.assertRaises(LearningError):
                await course_requests.handle(tutor, state, action("block_answer", "Большой", item_id=key))
        for answer, resolved, feedback in (
            ("Большой", False, "Уточните размер для второго гостя."),
            ("Un plato grande y otro pequeño.", True, "Оба размера названы."),
        ):
            await course_requests.handle(tutor, state, action("block_answer", answer, item_id=block["id"]))
            self.assertIn(answer, tutor.contexts[-1])
            self.assertIn(EXERCISE["reference"], tutor.contexts[-1])
            self.assertEqual((block["resolved"], block["feedback"]), (resolved, feedback))
            self.assertEqual(state["_reply"], feedback)
        with self.assertRaises(LearningError):
            await course_requests.handle(tutor, state, action("block_answer", "Ещё раз", item_id=block["id"]))
        self.assertEqual(state["topics"], topics)
        self.assertEqual(state["current"], "t2")
        self.assertEqual(state["card"], card)

    async def test_leaked_reference_is_neither_published_nor_recorded_as_feedback(self):
        state = lesson()
        tutor = FixtureTutor({"blocks": [EXERCISE | {"body": "Эталон: private exercise rubric"}]},
                             {"blocks": [EXERCISE]},
                             {"outcome": "incorrect", "feedback": "Попробуйте: private exercise rubric."})
        with self.assertRaises(ProviderError):
            await course_requests.handle(tutor, state, action("ask", "Ещё задача"))
        self.assertNotIn("learning_blocks", state)
        await course_requests.handle(tutor, state, action("ask", "Ещё задача"))
        block = state["learning_blocks"][0]
        with self.assertRaises(ProviderError):
            await course_requests.handle(tutor, state, action("block_answer", "Маленькая", item_id=block["id"]))
        self.assertIsNone(block["feedback"])
        self.assertFalse(block["resolved"])

    async def test_openrouter_contract_across_a_saved_lesson(self):
        state = lesson()
        outputs = iter([{"blocks": [EXERCISE]}, {"outcome": "correct", "feedback": "Оба заказа ясны."}])

        def responder(request):
            payload = json.loads(request.content)
            schema = payload["response_format"]["json_schema"]
            self.assertTrue(schema["strict"])
            for model in [schema["schema"], *schema["schema"].get("$defs", {}).values()]:
                self.assertEqual(set(model["required"]), set(model["properties"]))
                self.assertFalse(model["additionalProperties"])
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                                                        "message": {"content": json.dumps(next(outputs))}}]})

        with patch("services.llm.load_dotenv"), patch.dict(os.environ, {
            "MARSHO_LLM_URL": "https://openrouter.ai/api/v1", "MARSHO_LLM_KEY": "fixture",
            "MARSHO_LLM_MODEL": "fixture",
        }, clear=True):
            tutor = Tutor()
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            tutor.client = client
            await course_requests.handle(tutor, state, Action(kind="ask", educational=True, answer="Ещё задача",
                                                             request_id=uuid4(), revision=0))
            state = json.loads(json.dumps(state))
            block = state["learning_blocks"][0]
            await course_requests.handle(tutor, state, Action(kind="block_answer", answer="Dos platos distintos.",
                                                             item_id=block["id"], request_id=uuid4(), revision=1))
        self.assertTrue(block["resolved"])
        self.assertEqual(block["feedback"], "Оба заказа ясны.")
