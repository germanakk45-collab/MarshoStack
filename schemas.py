import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StringConstraints, field_validator, model_validator
from pydantic_core import PydanticCustomError

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1400)]
TheoryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=18000)]
MESSAGE_LIMIT = 20_000
AnswerText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MESSAGE_LIMIT)]
GoalText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MESSAGE_LIMIT)]
Mode = Literal["guided", "discovery"]
Source = Literal["demo", "live"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartLesson(StrictModel):
    request_id: UUID | None = None
    textbook: bool = False
    goal: GoalText
    source: Source
    mode: Mode | None = None
    course_id: Short | None = None
    course_entry: Literal["beginner", "experienced"] | None = None

    @model_validator(mode="after")
    def consistent_enrolment(self):
        if self.course_entry and not self.course_id or self.course_id and self.source != "live":
            raise ValueError("Invalid course enrolment")
        return self


class RenameChat(StrictModel):
    title: Short


class ProviderSettings(StrictModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    model: Annotated[str, StringConstraints(strip_whitespace=True, max_length=180)]
    key: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
    clear_key: bool = False


class Action(StrictModel):
    request_id: UUID
    revision: int = Field(ge=0)
    kind: Literal[
        "answer", "choose_mode", "next", "hint", "show_theory", "practice", "battle_start",
        "battle_reply", "battle_finish", "review_start", "review_answer", "review_later",
        "set_mode", "ask", "unknown", "review_unknown", "clarify", "reveal", "continue_revealed", "extend_course", "block_answer",
    ]
    item_id: str | None = Field(default=None, max_length=40)
    topic_id: str | None = Field(default=None, max_length=24)
    option_id: Literal["a", "b", "c"] | None = None
    answer: AnswerText = ""
    mode: Mode | None = None
    use_live: bool = False
    educational: bool = False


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


class ChoiceDraft(StrictModel):
    prompt: Text
    correct_answer: Short
    distractor_one: Short
    distractor_two: Short
    explanation: Text

    def question(self) -> Question:
        return Question(
            prompt=self.prompt, kind="choice", correct_id="a", reference=self.explanation,
            options=[
                Choice(id="a", text=self.correct_answer), Choice(id="b", text=self.distractor_one),
                Choice(id="c", text=self.distractor_two),
            ],
        )


class GuidedDraft(ChoiceDraft):
    theory: Text


class OpenDraft(StrictModel):
    theory: Text
    prompt: Text
    reference: Text


class DiscoveryDraft(OpenDraft):
    context: Text


class ChatReply(StrictModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3600)]


class QuestionDraft(StrictModel):
    kind: Literal["choice", "open"]
    prompt: Text
    reference: Text
    options: list[Short] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def consistent_options(self):
        if self.kind == "choice" and len({option.casefold() for option in self.options}) != 3:
            raise ValueError("A choice draft needs three distinct options, correct first")
        if self.kind == "open" and self.options:
            raise ValueError("An open draft cannot contain options")
        return self


class LessonDraft(StrictModel):
    theory: Text | None = None
    context: Text | None = None
    question: QuestionDraft
    ready_for_practice: StrictBool


class GuidedLessonDraft(LessonDraft):
    theory: TheoryText = Field(description="Complete Markdown lesson with titled sections and explanatory content.")

    @field_validator("theory")
    @classmethod
    def uses_markdown_sections(cls, value: str) -> str:
        fence = None
        has_heading = False
        has_body = False
        for line in value.splitlines():
            if fence:
                if re.fullmatch(rf"\s*{fence[0]}{{{len(fence)},}}\s*", line):
                    fence = None
                continue
            if opening := re.fullmatch(r"\s*(`{3,}|~{3,})\s*[\w+#.-]*\s*", line):
                fence = opening[1]
            elif re.match(r"\s*#{1,6}[ \t]+\S", line):
                has_heading = True
            elif has_heading and re.search(r"\w", line):
                has_body = True
        if fence:
            raise ValueError("A full lesson must close all Markdown code blocks")
        if not has_body:
            raise ValueError("A full lesson needs a Markdown heading followed by explanatory content outside code")
        return value


class LessonSection(StrictModel):
    purpose: Literal["explanation", "worked_example", "takeaway"]
    heading: Short
    lines: list[str] = Field(min_length=1, max_length=160)

    @field_validator("lines")
    @classmethod
    def has_content(cls, value: list[str]) -> list[str]:
        if not any(line.strip() for line in value):
            raise ValueError("A section needs content below its heading")
        return value


class GuidedLessonOutput(StrictModel):
    title: Short
    sections: list[LessonSection] = Field(min_length=4, max_length=12)
    context: Text | None = None
    question: QuestionDraft
    ready_for_practice: StrictBool

    @field_validator("sections")
    @classmethod
    def complete_chapter(cls, value: list[LessonSection]) -> list[LessonSection]:
        roles = {section.purpose for section in value}
        examples = {"\n".join(section.lines).strip() for section in value if section.purpose == "worked_example"}
        if not {"explanation", "takeaway"} <= roles or len(examples) < 2:
            raise ValueError("Explain the concepts, work through different examples and summarize the takeaways")
        return value

    def to_draft(self) -> GuidedLessonDraft:
        parts = [f"# {self.title}", *(f"## {s.heading}\n\n" + "\n".join(s.lines) for s in self.sections)]
        theory = "\n\n".join(parts)
        return GuidedLessonDraft(theory=theory, context=self.context, question=self.question,
                                 ready_for_practice=self.ready_for_practice)


# A bare label starts a clause; "the previous result is ..." describes a given.
_ANSWER_LABEL = (
    r"(?:\bthe (?:correct )?(?:answer|result)|\b(?:правильный|верный|итоговый) (?:ответ|результат)"
    r"|(?:^|(?<=[.!?;:,(\n]))[\s*`]*(?:answer|result|ответ|результат))\b"
    r"(?:\s+(?:is|equals|равен|составляет|будет)\b)?[\s*`]*"
    r"(?:[:=—–]|-\s)?[\s*`«\"'“]*"
)


class ContextExerciseOutput(StrictModel):
    context: Text
    prompt: Text
    reference: Text

    @model_validator(mode="after")
    def keeps_reference_private(self):
        answer = " ".join(self.reference.casefold().split()).rstrip(".!?").strip()
        if not answer:
            return self
        # A copied phrase is revealing on its own. A number or word can legitimately
        # occur among the givens, so only reject it when explicitly presented as the answer.
        prefix = r"(?<!\w)" if len(answer.split()) > 1 else _ANSWER_LABEL
        words = r"\s+".join(re.escape(word) for word in answer.split())
        pattern = re.compile(prefix + words + r"(?!\w|[.,]\d)")
        if any(pattern.search(field.casefold()) for field in (self.context, self.prompt)):
            raise PydanticCustomError("context_reveals_answer", "Context or prompt discloses the reference answer")
        return self

    def to_draft(self) -> LessonDraft:
        return LessonDraft(context=self.context, question=QuestionDraft(
            kind="open", prompt=self.prompt, reference=self.reference,
        ), ready_for_practice=True)


class TopicPlan(StrictModel):
    title: Short
    summary: Short
    requires: list[StrictInt] = Field(max_length=4)


class Plan(StrictModel):
    assessment: Short
    topics: list[TopicPlan] = Field(min_length=1, max_length=8)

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


class ProbeTurn(StrictModel):
    kind: Literal["clarify", "probe", "plan"]
    text: Text
    level: Literal["beginner", "experienced", "unknown"] | None = None
    question: QuestionDraft | None = None
    scope_id: str | None = None
    topics: list[TopicPlan] | None = Field(default=None, min_length=1, max_length=8)

    @model_validator(mode="after")
    def consistent_turn(self):
        if (self.kind == "probe") != (self.question is not None):
            raise ValueError("Only a probe turn must contain a question")
        if self.kind != "probe" and self.scope_id is not None:
            raise ValueError("Only a diagnostic question can name a scope")
        if (self.kind == "plan") != (self.topics is not None):
            raise ValueError("Only a plan turn must contain topics")
        if self.topics is not None:
            Plan(assessment="Диагностика", topics=self.topics)
        return self


class BeginnerTurn(ProbeTurn):
    kind: Literal["clarify", "plan"]
    question: None = None


class IntakeTurn(ProbeTurn):
    kind: Literal["clarify", "probe"]
    topics: None = None


class ClarifyTurn(IntakeTurn):
    kind: Literal["clarify"]
    question: None = None


class PlanOnlyTurn(BeginnerTurn):
    kind: Literal["plan"]
    topics: list[TopicPlan] = Field(min_length=1, max_length=8)


class RouteDraft(StrictModel):
    assessment: Short
    first_title: Short
    first_summary: Short
    second_title: Short
    second_summary: Short
    second_requires_first: bool

    def plan(self) -> Plan:
        return Plan(assessment=self.assessment, topics=[
            TopicPlan(title=self.first_title, summary=self.first_summary, requires=[]),
            TopicPlan(title=self.second_title, summary=self.second_summary,
                      requires=[1] if self.second_requires_first else []),
        ])


class Assessment(StrictModel):
    outcome: Literal["correct", "incorrect", "uncertain"]
    feedback: Text


class DiagnosticTurn(ProbeTurn):
    diagnostic_assessment: Assessment


class LearnerClaim(StrictModel):
    topic: Short
    source_id: Short


class LearnerProfile(StrictModel):
    claimed: list[LearnerClaim] = Field(max_length=8)
    difficulties: list[LearnerClaim] = Field(max_length=8)
    unfamiliar: list[LearnerClaim] = Field(max_length=8)
    goals: list[LearnerClaim] = Field(max_length=8)


class ScopedTurn(StrictModel):
    kind: Literal["probe", "ready"]
    text: Text
    scope_id: Short | None = None
    question: QuestionDraft | None = None

    @model_validator(mode="after")
    def consistent_turn(self):
        asking = self.kind == "probe"
        if asking != (self.question is not None) or asking != (self.scope_id is not None):
            raise ValueError("A scoped probe must name a skill and contain a question")
        return self


class ScopedAssessmentTurn(ScopedTurn):
    diagnostic_assessment: Assessment


class FirstScopedTurn(ScopedTurn):
    kind: Literal["probe"]


class ScopeReview(StrictModel):
    allowed: bool
    measures_skill: bool


class Hint(StrictModel):
    text: Short


class BattleOpening(StrictModel):
    suitable: bool
    prompt: Text


class BattleReply(StrictModel):
    text: Text
