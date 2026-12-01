from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1400)]
AnswerText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1400)]
Mode = Literal["guided", "discovery"]
Source = Literal["demo", "live"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartLesson(StrictModel):
    goal: Short
    source: Source


class Action(StrictModel):
    request_id: UUID
    revision: int = Field(ge=0)
    kind: Literal[
        "answer", "choose_mode", "next", "hint", "show_theory", "practice", "battle_start",
        "battle_reply", "battle_finish", "review_start", "review_answer", "review_later",
    ]
    item_id: str | None = Field(default=None, max_length=40)
    topic_id: str | None = Field(default=None, max_length=24)
    option_id: Literal["a", "b", "c"] | None = None
    answer: AnswerText = ""
    mode: Mode | None = None


class Choice(StrictModel):
    id: Literal["a", "b", "c"]
    text: Short


class Question(StrictModel):
    prompt: Text
    kind: Literal["choice", "open"]
    options: list[Choice] = Field(max_length=3)
    correct_id: Literal["a", "b", "c"] | None
    reference: Text

    @model_validator(mode="after")
    def consistent_options(self):
        ids = {option.id for option in self.options}
        if self.kind == "choice":
            if ids != {"a", "b", "c"} or self.correct_id not in ids:
                raise ValueError("A choice question needs distinct a/b/c options and a valid key")
            if len({option.text.casefold() for option in self.options}) != 3:
                raise ValueError("Options must have different content")
        elif self.options or self.correct_id is not None:
            raise ValueError("An open question cannot contain options or a choice key")
        return self


class Step(StrictModel):
    theory: Text
    question: Question


class TopicPlan(StrictModel):
    title: Short
    summary: Short
    requires: list[int] = Field(max_length=4)


class Plan(StrictModel):
    assessment: Short
    topics: list[TopicPlan] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def valid_dependencies(self):
        titles = {topic.title.casefold() for topic in self.topics}
        if len(titles) != len(self.topics):
            raise ValueError("Topic titles must be distinct")
        # Номер предпосылки всегда меньше номера темы: циклы невозможны.
        for index, topic in enumerate(self.topics, 1):
            if len(set(topic.requires)) != len(topic.requires) or any(
                not 1 <= number < index for number in topic.requires
            ):
                raise ValueError("Prerequisites must be distinct earlier topic numbers")
        return self


class Assessment(StrictModel):
    outcome: Literal["correct", "incorrect", "uncertain"]
    feedback: Text


class Hint(StrictModel):
    text: Short


class BattleOpening(StrictModel):
    suitable: bool
    prompt: Text


class BattleReply(StrictModel):
    text: Text
