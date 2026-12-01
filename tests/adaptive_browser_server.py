"""Isolated test-only server. Its scripted tutor does not contact OpenRouter."""

import argparse
import sys
from pathlib import Path
from threading import Thread

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from main import create_app
from schemas import Assessment, BattleOpening, BattleReply, Hint, LessonDraft, ProbeTurn
from services.llm import ProviderError
from test_adaptive import CHOICE_CHECK, CORRECT, GUIDED, PRACTICE, TOPICS


class BrowserFixture:
    available = True

    def __init__(self):
        self.fail_english_once = True

    async def generate(self, role, instruction, schema, context):
        goal = context.get("цель", "")
        english = "A2" in goal
        if schema is ProbeTurn:
            if goal == "Хочу изучать программирование":
                if not context["уточнения"]:
                    return schema(kind="clarify", text="Какую задачу вы хотите решать с помощью программирования?")
                return schema.model_validate({
                    "kind": "probe", "text": "Начнём с примера про файлы.",
                    "question": {"kind": "open", "prompt": "Как можно обработать все файлы .txt в одной папке?",
                                 "reference": "Перебрать имена файлов и отобрать нужное расширение."},
                })
            if not context["наблюдения"]:
                prompt = ("Write one sentence about how you usually get to work." if english else
                          "В Python есть функция со списком книг. Что должен сделать браузер, чтобы вызвать её через HTTP?")
                return schema.model_validate({
                    "kind": "probe", "text": "Проверим навык на уровне A2." if english else "Python заново не проходим.",
                    "question": {"kind": "open", "prompt": prompt,
                                 "reference": "I usually go to work by bus." if english else "Отправить HTTP-запрос."},
                })
            topics = [{"title": "Повседневные поездки", "summary": "Описать привычку простым предложением.",
                       "requires": []}] if english else TOPICS
            return schema.model_validate({"kind": "plan", "text": "Закрепим Present Simple." if english else
                                          "Свяжем знакомую функцию с HTTP и маршрутами FastAPI.", "topics": topics})
        if schema is LessonDraft:
            if english:
                return schema.model_validate({
                    "theory": "Для привычки используйте **I usually …**: I usually walk to the station.",
                    "question": {"kind": "open", "prompt": "How do you usually get to the station?",
                                 "reference": "I usually go to the station by bike."},
                    "ready_for_practice": True,
                })
            if context["этап"] == "practice":
                return schema.model_validate(PRACTICE)
            if context["режим"] == "discovery":
                return schema.model_validate({
                    "context": "Один сервер получает запросы /books и /authors. Каждая функция возвращает свои данные.",
                    "theory": "Маршрут связывает метод и адрес со своей функцией. Например, GET /books вызывает books.",
                    "question": {"kind": "open", "prompt": "Как сервер выбирает обработчик для /authors?",
                                 "reference": "Сопоставляет URL с зарегистрированным маршрутом."},
                    "ready_for_practice": True,
                })
            if context["предыдущие попытки"]:
                return schema.model_validate(CHOICE_CHECK)
            return schema.model_validate(GUIDED | {"ready_for_practice": False})
        if schema is Assessment:
            if english and self.fail_english_once:
                self.fail_english_once = False
                raise ProviderError("Тестовая ошибка провайдера. Попробуйте ещё раз.")
            if "адрес" in context["ответ ученика"] or "GET" in context["ответ ученика"]:
                return schema(outcome="correct", feedback="Вы показали путь запроса от клиента к серверу.")
            return schema.model_validate(CORRECT)
        if schema is Hint:
            return schema(text="Сравните, какая часть запроса различается в двух случаях.")
        if schema is BattleOpening:
            return schema(suitable=True, prompt="Нужно ли всегда считать пустой список ошибкой? Защитите позицию.")
        if schema is BattleReply:
            if "итог" in instruction:
                return schema(text="Мы различили формат успешного ответа и способ его показать.")
            return schema(text="Пустой список может быть результатом корректного запроса.")
        raise AssertionError(f"Unexpected scripted schema: {schema.__name__}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    server = uvicorn.Server(uvicorn.Config(
        create_app(args.db, BrowserFixture()), host="127.0.0.1", port=args.port, access_log=False,
    ))

    def stop_on_stdin():
        sys.stdin.readline()
        server.should_exit = True

    Thread(target=stop_on_stdin, daemon=True).start()
    server.run()
