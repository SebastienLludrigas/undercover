"""The request bodies of the backend's write operations."""

from typing import Literal, Self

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


class RunClaims(BaseModel):
    claim_ids: list[str]


class StartClaim(BaseModel):
    thread_id: str = Field(min_length=1)
    run_id: str | None


class Step(BaseModel):
    kind: Literal["tool_call", "tool_result", "message"]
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


class SignOff(BaseModel):
    handler_id: str
