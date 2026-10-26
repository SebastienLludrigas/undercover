"""The request bodies of the backend's write operations."""

from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator


class StartRun(BaseModel):
    run_id: str = Field(min_length=1)
    cap: int = Field(ge=1)


class Todo(BaseModel):
    content: str = Field(min_length=1)
    status: Literal["to_do", "in_progress", "done", "left_for_handler"]


class Todos(BaseModel):
    todos: list[Todo]


class FinishRun(BaseModel):
    summary: str


class StartClaim(BaseModel):
    thread_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)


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


class SignOff(BaseModel):
    handler_id: str
