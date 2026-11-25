"""The request bodies of the backend's write operations."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, model_validator

EvalSet = Literal["evaluation", "held_out"]


class StartDispatch(BaseModel):
    n: int = Field(ge=1, le=25)


class StartEvaluation(StartDispatch):
    eval_set: EvalSet
    tiny: bool


class OpenDispatch(BaseModel):
    run_id: str = Field(min_length=1)
    n: int = Field(ge=1, le=25)
    model: str = Field(min_length=1)
    reasoning_effort: str = Field(min_length=1)


class OpenEvaluation(OpenDispatch):
    eval_set: EvalSet
    tiny: bool
    version: int = Field(ge=1)
    round_id: str | None


class OpenRound(BaseModel):
    round_id: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)
    started_by: str = Field(min_length=1)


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


class RecordedDecision(ProposalDecision):
    handler: str = Field(min_length=1)


class ImproverCall(BaseModel):
    model: str = Field(min_length=1)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    cost: float = Field(ge=0)


class RunClaims(BaseModel):
    claim_ids: list[str]


class StartClaim(BaseModel):
    thread_id: str = Field(min_length=1)
    run_id: str | None


class Step(BaseModel):
    kind: Literal[
        "screening", "tool_call", "tool_result", "lookup", "refusal", "message"
    ]
    content: str


class Failure(BaseModel):
    error: str


class Decision(BaseModel):
    decision: Literal["approve", "decline", "refer"]
    payout: float = Field(ge=0)
    section: str = Field(min_length=1)
    reason: str = Field(min_length=1)

    @model_validator(mode="after")
    def payout_fits_decision(self) -> Self:
        """An approval pays something; a decline or referral pays nothing."""
        if self.decision == "approve" and self.payout == 0:
            raise ValueError("An approval needs a payout above zero")
        if self.decision != "approve" and self.payout != 0:
            raise ValueError("A decline or referral needs a payout of zero")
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
