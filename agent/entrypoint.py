"""The UnderCover Agent as an AgentCore app, its entry point beside the command
line. It takes the app's payloads, one operation each, and starts their work on
threads of its own, which the AgentCore app's /ping reports as busy until they
end. Off AgentCore Runtime, every payload but a health check needs the agent's
API key."""

import logging
import os
import random
import secrets
import threading
from collections.abc import Callable
from functools import cache, partial
from typing import Annotated, Any, Literal

import httpx
import psycopg
from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from starlette.exceptions import HTTPException

from agent import (
    api,
    credentials,
    handler_answer,
    harness,
    improver,
    improver_api,
    work,
)

logger = logging.getLogger("uvicorn.error")

app = BedrockAgentCoreApp()

HEALTH = {"operation": "health"}
ACCEPTED = {"accepted": True}


class Operation(BaseModel):
    """A payload: its operation and that operation's inputs, each required, of its
    type and none extra."""

    model_config = ConfigDict(strict=True, extra="forbid")


class Health(Operation):
    operation: Literal["health"]


class WorkRun(Operation):
    operation: Literal["work_run"]
    run_id: str = Field(min_length=1)


class WorkRound(Operation):
    operation: Literal["work_round"]
    round_id: str = Field(min_length=1)


class CarryRoundOn(Operation):
    operation: Literal["carry_round_on"]
    round_id: str = Field(min_length=1)
    proposal_id: int


class StopRound(Operation):
    operation: Literal["stop_round"]
    round_id: str


class ResumeClaim(Operation):
    operation: Literal["resume_claim"]
    claim_id: str


Payload = Annotated[
    Health | WorkRun | WorkRound | CarryRoundOn | StopRound | ResumeClaim,
    Field(discriminator="operation"),
]
PAYLOAD = TypeAdapter[Payload](Payload)


def has_the_key(headers: dict[str, str] | None) -> bool:
    """Say whether a request carries the agent's key as its bearer token."""
    key = os.getenv("UNDERCOVER_API_KEY")
    given = (headers or {}).get("Authorization", "")
    return bool(key) and secrets.compare_digest(
        given.encode(), f"Bearer {key}".encode()
    )


@cache
def ready() -> None:
    """Get the agent ready, once in the process: on Runtime, a random state of
    its own and the settings from Identity; then the agent's key, and the pool
    when there is a DATABASE_URL."""
    if credentials.on_runtime():
        random.seed()
        credentials.fetch()
    api.api_key()
    if os.getenv("DATABASE_URL"):
        harness.pool()


READY = threading.Lock()
NOT_READY = (
    RuntimeError,
    ValueError,
    httpx.HTTPError,
    psycopg.Error,
    BotoCoreError,
    ClientError,
)


def get_ready() -> None:
    """Get the agent ready, or answer 503 and try again on the next request."""
    with READY:
        try:
            ready()
        except NOT_READY as error:
            message = f"The agent couldn't get ready: {error}"
            raise HTTPException(503, message) from error


def read(payload: Any) -> Payload:
    """Read a payload as its operation, or answer 400 with what's wrong."""
    try:
        return PAYLOAD.validate_python(payload)
    except ValidationError as error:
        raise HTTPException(400, wrong(error)) from error


def wrong(error: ValidationError) -> str:
    """What's wrong with a payload, in words: each input with its error."""
    return "; ".join(
        f"{found['loc'][-1]}: {found['msg']}" if found["loc"] else found["msg"]
        for found in error.errors()
    )


def start_work(name: str, job: Callable[[], None]) -> None:
    """Run a job on a thread of its own, which /ping reports as busy until it
    ends, however it ends."""
    task_id = app.add_async_task(name)

    def go() -> None:
        try:
            job()
        finally:
            app.complete_async_task(task_id)

    threading.Thread(target=go, name=name).start()


def work_run(payload: WorkRun) -> None:
    """Work a running run, a dispatch or an evaluation, beside any other work."""
    found = api.get_run(payload.run_id)
    if found["status"] != "running":
        raise work.Refused(f"Run {payload.run_id} isn't running")
    start_work(f"Run {payload.run_id}", partial(work.run, found))


def round_to_work(round_id: str) -> dict[str, Any]:
    """Read an open round, or refuse one that isn't open."""
    found = improver_api.get_round(round_id)
    if found["status"] != "open":
        raise work.Refused(f"Round {found['round_no']} isn't open")
    return found


def work_round(payload: WorkRound) -> None:
    """Start an open round's first stretch of work."""
    found = round_to_work(payload.round_id)
    stretch = partial(improver.first_stretch, found)
    job = partial(work.work_round, payload.round_id, stretch)
    start_work(f"Round {found['round_no']}", job)


def review_of(found: dict[str, Any], proposal_id: int) -> dict[str, str]:
    """A handler's review of a round's proposal, as the improver takes it: the
    decision, and the reason for a rejection. Refuse a proposal with none."""
    proposal = next(
        (p for p in found["proposals"] if p["proposal_id"] == proposal_id), None
    )
    if proposal is None:
        raise work.Refused(f"Proposal {proposal_id} not found")
    if proposal["status"] == "waiting":
        raise work.Refused(f"Proposal {proposal_id} has no review")
    if proposal["status"] == "approved":
        return {"decision": "approve", "reason": ""}
    return {"decision": "reject", "reason": proposal["rejection"]}


def carry_round_on(payload: CarryRoundOn) -> None:
    """Carry an open round on from a handler's review of its proposal."""
    found = round_to_work(payload.round_id)
    review = review_of(found, payload.proposal_id)
    stretch = partial(improver.go_on, payload.round_id, review)
    job = partial(work.work_round, payload.round_id, stretch)
    start_work(f"Round {found['round_no']}", job)


def resume_claim(payload: ResumeClaim) -> None:
    """Resume a paused claim with its handler's answer, beside any run."""
    claim_id = payload.claim_id
    found = api.get_claim(claim_id)
    if not harness.paused(found):
        raise work.Refused(f"Claim {claim_id} isn't paused")
    answer = handler_answer.answer_of(found)
    if answer is None:
        raise work.Refused(f"Claim {claim_id} is waiting for sign-off")
    if answer["answer"] == "sent_back":
        api.take_sent_back_claim(claim_id, None)
    start_work(f"Claim {claim_id}", partial(work.resume, claim_id))


def operate(operation: Payload) -> dict[str, bool]:
    """Do an operation: answer a health check, or start its work."""
    match operation:
        case Health():
            return {"healthy": True}
        case WorkRun():
            work_run(operation)
        case WorkRound():
            work_round(operation)
        case CarryRoundOn():
            carry_round_on(operation)
        case StopRound():
            logger.info("Round %s stopped", operation.round_id)
        case ResumeClaim():
            resume_claim(operation)
    return ACCEPTED


@app.entrypoint
def invoke(payload: Any, context: RequestContext) -> dict[str, Any]:
    """Take one payload from the app: check its key off Runtime, get ready, read
    its operation and do it. The answer is `{"healthy": true}`, `{"accepted":
    true}` once the work has started, or `{"refused": <reason>}`, the app's own
    refusals included."""
    off_runtime = not credentials.on_runtime()
    if payload != HEALTH and off_runtime and not has_the_key(context.request_headers):
        raise HTTPException(401, "This needs the agent's API key")
    get_ready()
    operation = read(payload)
    try:
        return operate(operation)
    except work.Refused as refusal:
        return {"refused": str(refusal)}
    except httpx.HTTPStatusError as refusal:
        return {"refused": api.refusal(refusal)}
