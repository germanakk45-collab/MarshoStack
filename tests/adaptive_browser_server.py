"""Isolated test-only server. Its scripted tutor does not contact OpenRouter."""

import argparse
import asyncio
import sys
from pathlib import Path
from threading import Thread

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from main import create_app
from schemas import (
    Assessment, BattleOpening, BattleReply, BeginnerTurn, DiagnosticTurn, GuidedLessonDraft, Hint, LessonDraft, ProbeTurn,
)
from services.llm import ProviderError
from test_adaptive import CHOICE_CHECK, CORRECT, GUIDED, PRACTICE, TOPICS


class BrowserFixture:
    available = True

    def __init__(self):
        self.fail_english_once = True
        self.fail_slow_once = True

    async def generate(self, role, instruction, schema, context):
        goal = context.get("цель", "")
        if goal.startswith("Медленный сбой"):
            if self.fail_slow_once:
                self.fail_slow_once = False
                await asyncio.sleep(2.5)
                raise ProviderError("Тестовый сбой после переключения.")
            return schema(kind="clarify", text="После сбоя можно продолжить.")
        if goal.startswith("Медленный учебный чат"):
            await asyncio.sleep(2.5)
            return schema(kind="clarify", text="Какой результат нужен в этом медленном чате?")
        if goal.startswith("Длинная учебная цель"):
            return schema(kind="clarify", text="Какой результат нужен для длинной цели?")
        english = "английский" in goal
        german = "немецкий" in goal
        python_beginner = "Python с нуля" in goal
        experienced_python = "Я немного знаю Python" in goal
        javascript = "JavaScript" in goal
        if schema is BeginnerTurn:
            title = "Приветствие по-немецки" if german else "Приветствие и имя" if english else "Первый вывод в Python"
            summary = "Научимся здороваться и называть себя." if english or german else "Научимся показывать текст на экране."
            return schema(kind="plan", text=summary, topics=[
                {"title": title, "summary": summary, "requires": []},
                {"title": "Первый короткий диалог" if english or german else "Сохранение текста",
                 "summary": "Применим уже известное в новой ситуации.", "requires": [1]},
            ])
        if issubclass(schema, ProbeTurn):
            assessment = {"diagnostic_assessment": CORRECT} if schema is DiagnosticTurn else {}
            if experienced_python:
                if not context["наблюдения"] and not assessment:
                    return schema(kind="probe", text="Проверим, как вы связываете условие и цикл.",
                                  question={"kind": "open", "prompt": "Как посчитать чётные числа в списке?",
                                            "reference": "Перебрать список и увеличить счётчик при делении на два без остатка."})
                return schema(kind="plan", text="Начнём с разделения программы на части.", **assessment, topics=[
                    {"title": "Разделение программы", "summary": "Выделяем работу с данными и вывод.", "requires": []},
                    {"title": "Первая программа целиком", "summary": "Соединяем части.", "requires": [1]},
                ])
            if javascript:
                if not context["наблюдения"] and not assessment:
                    return schema.model_validate({
                        "kind": "probe", "text": "Используем знакомую разметку как основу.",
                        "question": {"kind": "open", "prompt": "Что должно произойти при нажатии на кнопку?",
                                     "reference": "Нажатие вызывает предусмотренное действие."},
                    })
                return schema(kind="plan", text="Разметку и стили не повторяем.", **assessment, topics=[
                    {"title": "События JavaScript", "summary": "Реакция на нажатие.", "requires": []},
                    {"title": "Обновление страницы", "summary": "Меняем надпись без перезагрузки.", "requires": [1]},
                ])
            if goal == "Хочу изучать программирование":
                if not context["уточнения"]:
                    return schema(kind="clarify", text="Какую задачу вы хотите решать с помощью программирования?")
                return schema.model_validate({
                    "kind": "probe", "text": "Начнём с примера про файлы.",
                    "question": {"kind": "open", "prompt": "Как можно обработать все файлы .txt в одной папке?",
                                 "reference": "Перебрать имена файлов и отобрать нужное расширение."},
                })
            if not context["наблюдения"] and not assessment:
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
                                          "Свяжем знакомую функцию с HTTP и маршрутами FastAPI.", "topics": topics}
                                         | assessment)
        if schema in {LessonDraft, GuidedLessonDraft}:
            if context["этап"] == "practice" and (german or python_beginner):
                prompt, reference = ("Поздоровайтесь по-немецки утром.", "Guten Morgen!") if german else (
                    "Напишите строку Python, которая выводит «Старт».", 'print("Старт")')
                return schema.model_validate({
                    "question": {"kind": "open", "prompt": prompt, "reference": reference},
                    "ready_for_practice": False,
                })
            if german or experienced_python:
                material, prompt, reference = (
                    ("## Приветствия утром\n\n**Guten Morgen** значит «доброе утро». Утром эта фраза подходит "
                     "и для знакомого, и для незнакомого человека.\n\n### Разбор\n\n"
                     "`Guten Morgen, Anna!` — сначала приветствие, затем обращение по имени.",
                     "Что сказать знакомому утром?", "Guten Morgen!")
                    if german else
                    ("## Выделяем отдельные действия\n\nЦикл и условие решают задачу подсчёта. "
                     "Вывод результата — другое действие: его полезно оставить отдельной частью.\n\n"
                     "### Разбор примера\n\nСумму заказа считаем отдельно от печати чека.",
                     "Что стоит вынести отдельно от подсчёта?", "Вывод результата.")
                )
                return schema.model_validate({"theory": material, "ready_for_practice": True,
                                              "question": {"kind": "open", "prompt": prompt, "reference": reference}})
            if context["этап"] == "practice" and english:
                return schema.model_validate({
                    "context": "Вы впервые знакомитесь с коллегой по имени Sam.",
                    "question": {"kind": "open", "prompt": "Поздоровайтесь и представьтесь двумя фразами.",
                                 "reference": "Hello! My name is Alex."},
                    "ready_for_practice": False,
                })
            if english or python_beginner or javascript:
                material, prompt, reference = (
                    ("## Первые фразы\n\n**Hello** значит «здравствуйте». Чтобы назвать имя, добавьте "
                     "`My name is` и своё имя.\n\n### Разбор\n\n`Hello! My name is Anna.` Сначала Анна здоровается, "
                     "потом представляется.\n\n### Главное\n\n`Hello` — приветствие, `My name is` — знакомство.",
                     "Как представится человек по имени Lee?", "My name is Lee.")
                    if english else
                    ("## Как работает вывод\n\n`print` показывает значение на экране. Кавычки отмечают текст.\n\n"
                     "### Разбор примера\n\n```python\nprint(\"Привет\")\n```\n\n"
                     "Python выводит только слово **Привет**.\n\n| Запись | Роль |\n| --- | --- |\n"
                     "| `print` | Показывает значение |\n| Кавычки | Обозначают текст |\n\n"
                     "### Типичная ошибка\n\nБез кавычек имя будет прочитано как имя переменной.",
                     "Что появится после print(\"Мир\")?", "Мир.")
                    if python_beginner else
                    ("## Что такое событие\n\nНажатие сообщает браузеру, что нужно вызвать связанную функцию. "
                     "Она называется **обработчиком**. Когда пользователь нажимает кнопку, функция меняет надпись.",
                     "Когда будет вызван обработчик нажатия?", "Когда пользователь нажмёт кнопку.")
                )
                return schema.model_validate({"theory": material, "ready_for_practice": True,
                                              "question": {"kind": "open", "prompt": prompt, "reference": reference}})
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
