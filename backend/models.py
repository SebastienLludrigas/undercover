"""The request bodies of the backend's write operations."""

from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, Field, model_validator
from pydantic_core import PydanticCustomError

EvalSet = Literal["evaluation", "held_out"]


class StartDispatch(BaseModel):
    n: int = Field(ge=1, le=25)


class StartEvaluation(StartDispatch):
    eval_set: EvalSet
    tiny: bool


class OpenRun(BaseModel):
    run_id: str = Field(min_length=1)
    n: int = Field(ge=1, le=25)
    model: str = Field(min_length=1)
    reasoning_effort: str = Field(min_length=1)


class NewEvaluation(OpenRun):
    """An evaluation to create: its run, its set, and the version it evaluates."""

    eval_set: EvalSet
    tiny: bool
    version: int = Field(ge=1)


class OpenEvaluation(NewEvaluation):
    """One of a round's evaluations, which the improver opens."""

    round_id: str = Field(min_length=1)


class Configuration(BaseModel):
    instructions: str = Field(min_length=1)
    model: str = Field(min_length=1)
    reasoning_effort: str = Field(min_length=1)


class Recipe(BaseModel):
    recipe: str = Field(min_length=1)


class ChangeProposal(BaseModel):
    """A new version of the claim agent's configuration, with the improver's reason."""

    kind: Literal["change"]
    content: Configuration
    reason: str = Field(min_length=1)


class RecipeProposal(BaseModel):
    """A new version of the improver's recipe, with its reason."""

    kind: Literal["recipe"]
    content: Recipe
    reason: str = Field(min_length=1)


Proposal = Annotated[ChangeProposal | RecipeProposal, Field(discriminator="kind")]


class ProposalDecision(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str


class ImproverCall(BaseModel):
    model: str = Field(min_length=1)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    cost: float = Field(ge=0)


class RunClaims(BaseModel):
    claim_ids: list[str]


class StopReason(BaseModel):
    reason: str = Field(min_length=1)


class StartClaim(BaseModel):
    thread_id: str = Field(min_length=1)
    run_id: str | None


class Step(BaseModel):
    kind: Literal[
        "screening",
        "tool_call",
        "tool_result",
        "lookup",
        "memory_search",
        "memory_save",
        "refusal",
        "message",
    ]
    content: str


class SendBack(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


class TakeClaim(BaseModel):
    run_id: str | None


class Failure(BaseModel):
    error: str


def section_14(missing: str) -> PydanticCustomError:
    """A decision record that falls short of claims manual section 14."""
    template = "Claims manual section 14: {missing}"
    return PydanticCustomError("section_14", template, {"missing": missing})


NEEDED = {
    "section": "a decision record needs the section it relies on",
    "reason": "a decision record needs a reason",
    "decided_by": "a decision record needs who or what made the decision",
}


class Decision(BaseModel):
    """A decision as claims manual section 14 asks for it, checked before the
    claim is read."""

    decision: Literal["approve", "decline", "refer"]
    payout: float = Field(ge=0)
    section: str
    reason: str
    decided_by: str

    @model_validator(mode="after")
    def meets_section_14(self) -> Self:
        """A section, a reason and a maker, none of them blank, and a payout that
        fits the decision: an approval pays something, a decline or a referral
        nothing."""
        for field, missing in NEEDED.items():
            if not getattr(self, field).strip():
                raise section_14(missing)
        if self.decision == "approve" and self.payout == 0:
            raise section_14("an approval needs a payout above zero")
        if self.decision != "approve" and self.payout != 0:
            raise section_14("a decline or a referral pays nothing")
        return self


class Payment(BaseModel):
    amount: float


class ModelCall(BaseModel):
    run_id: str | None
    model: str = Field(min_length=1)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    cost: float = Field(ge=0)


class WorkTime(BaseModel):
    run_id: str | None
    started_at: str = Field(min_length=1)
    seconds: float = Field(ge=0)


Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str
    amount: float
    quantity: int = Field(ge=1)
    kind: Literal[
        "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
    ]
    nights: int
    hours: float


class PayoutRequest(BaseModel):
    benefit: Benefit
    lines: list[Line]
    paid_by_others: float


class Objectives(BaseModel):
    """The business objectives: floors on held-out accuracy and the judge's grade."""

    accuracy: float = Field(ge=0, le=1)
    grade: float = Field(ge=0, le=3)


class Measures(BaseModel):
    """A value for each measure a new version is compared on."""

    accuracy: float = Field(ge=0)
    grade: float = Field(ge=0)
    cost_per_claim: float = Field(ge=0)
    seconds_per_claim: float = Field(ge=0)


class PlatformSettings(BaseModel):
    """Every setting a handler can change."""

    payout_approval_limit: float = Field(gt=0)
    objectives: Objectives
    noise: Measures
    tolerance: Measures
    round_spending_limit: float = Field(gt=0)
    round_claim_agents: int = Field(ge=1, le=25)


class CopilotMessage(BaseModel):
    message: str = Field(min_length=1, max_length=4000, pattern=r"\S")


class ConfirmationAnswer(BaseModel):
    answer: Literal["sign_off", "cancel"]


class CopilotStep(BaseModel):
    kind: Literal["tool_call", "tool_result"]
    content: dict[str, Any]


class Pause(BaseModel):
    claim_id: str = Field(min_length=1)
    seconds: float = Field(ge=0)


class TurnFinish(BaseModel):
    answer: str
    model_calls: int = Field(ge=0)
    cost: float = Field(ge=0)
    seconds: float = Field(ge=0)


class TurnFailure(BaseModel):
    error: str
    seconds: float = Field(ge=0)
