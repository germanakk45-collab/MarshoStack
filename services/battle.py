import re
from difflib import SequenceMatcher

from schemas import BattleOpening, BattleReply
from services import demo
from services.llm import ProviderError, Tutor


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
        "Не выставляй баллы, не повторяй реплики и не задавай нового вопроса."
        if finish else
        "Ответь именно на слова ученика, а не на вводный вопрос. Назови один сильный момент "
        "последнего довода и один конкретный контраргумент либо признай обоснованную поправку. "
        "Не повторяй уже сказанное и не требуй знаний из других тем."
    )
    result = await tutor.generate(
        "battle", instruction, BattleReply,
        battle_context(topic) | {"дискуссия": messages},
    )
    def normalize(text: str) -> str:
        return re.sub(r"\W+", "", text).casefold()

    text = normalize(result.text)
    if any(SequenceMatcher(None, text, normalize(m["text"])).ratio() >= 0.88
           for m in messages if m["role"] == "tutor"):
        raise ProviderError("Модель повторила прежнюю реплику. Попробуйте переформулировать довод.")
    return result.text
