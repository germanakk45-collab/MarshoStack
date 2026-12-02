"""Isolated UI acceptance fixture. Never contacts an external model."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adaptive_browser_server import BrowserFixture
from main import create_app
from schemas import Assessment, BattleOpening, BattleReply, ChatReply


class Fixture(BrowserFixture):
    def metadata(self):
        return {"model":"scripted-acceptance", "live_available":True, "has_key":False, "url":"http://localhost"}

    async def generate(self, role, instruction, schema, context):
        if schema is BattleOpening and "ensalada" in context.get("проверенный пример", ""):
            return schema(suitable=True, prompt="Можно ли опустить размер порции, если официант видит меню? Обоснуйте ответ.")
        if schema is BattleReply and "ensalada" in context.get("проверенный пример", ""):
            if "итог" in instruction:
                return schema(text="Вы объяснили, как указание размера снимает двусмысленность.")
            return schema(text="Размер помогает уточнить заказ, когда в меню несколько порций.")
        if schema is ChatReply:
            return schema(text="Тестовый наставник: сравните новый случай с примером из текущей темы.")
        if schema is Assessment and context.get("ответ ученика") == "неверный ответ":
            return schema(outcome="incorrect", feedback="Смысл ответа отличается от ситуации.")
        return await super().generate(role, instruction, schema, context)


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        uvicorn.run(create_app(Path(directory) / "courses.sqlite3", Fixture()),
                    host="127.0.0.1", port=38163, access_log=False)
