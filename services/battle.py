from schemas import BattleOpening, BattleReply
from services import demo
from services.llm import Tutor


async def open_battle(tutor: Tutor, source: str, topic: dict) -> BattleOpening:
    if source == "demo":
        return BattleOpening.model_validate(demo.battle_open(topic["title"]))
    return await tutor.generate(
        "battle", "Оцени, есть ли полезный спор по этому материалу. Если да, suitable=true, "
        "prompt — одно ясное спорное утверждение с вопросом. Если нет, suitable=false "
        "и кратко скажи почему.",
        BattleOpening, battle_context(topic),
    )


def battle_context(topic: dict) -> dict:
    return {
        "изученная тема": topic["title"],
        "объяснение": topic["material"]["theory"],
        "проверенный пример": topic["material"]["question"]["reference"],
    }


async def respond(tutor: Tutor, source: str, topic: dict, messages: list[dict], finish: bool) -> str:
    if source == "demo":
        return demo.battle_reply(messages[-1]["text"], finish)
    instruction = (
        "Подведи краткий итог состоявшейся дискуссии: сильный аргумент, возможное улучшение. "
        "Не добавляй новую тему."
        if finish else
        "Отреагируй на последний довод: один контраргумент или признание поправки и один встречный вопрос. "
        "Оставайся в изученном материале; не требуй новых знаний."
    )
    result = await tutor.generate(
        "battle", instruction, BattleReply,
        battle_context(topic) | {"дискуссия": messages},
    )
    return result.text
