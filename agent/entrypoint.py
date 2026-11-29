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
import uuid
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


class StartDispatch(Operation):
    operation: Literal["start_dispatch"]
    n: int = Field(ge=1, le=25)


class StartEvaluation(Operation):
    operation: Literal["start_evaluation"]
    n: int = Field(ge=1, le=25)
    eval_set: Literal["evaluation", "held_out"]
    tiny: bool


class StartRound(Operation):
    operation: Literal["start_round"]
    started_by: str = Field(min_length=1)


class DecideProposal(Operation):
    operation: Literal["decide_proposal"]
    round_id: str
    proposal_id: int
    decision: Literal["approve", "reject"]
    reason: str
    handler: str = Field(min_length=1)


class StopRound(Operation):
    operation: Literal["stop_round"]
    round_id: str


class ResumeClaim(Operation):
    operation: Literal["resume_claim"]
    claim_id: str


Payload = Annotated[
    Health
    | StartDispatch
    | StartEvaluation
    | StartRound
    | DecideProposal
    | StopRound
    | ResumeClaim,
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
    its own and the settings from Identity; then the agent's key, the pool when
    there is a DATABASE_URL, and the runs a stop left running marked stopped."""
    if credentials.on_runtime():
        random.seed()
        credentials.fetch()
    api.api_key()
    if os.getenv("DATABASE_URL"):
        harness.pool()
    stopped = api.stop_runs()
    if stopped:
        logger.warning("Marked stopped: %s", ", ".join(stopped))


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


def start_run(holder: str, n: int, open_run: work.OpenRun) -> None:
    """Start a run, unless a run or a round's stretch is going."""
    work.running.take(holder)
    start_work(holder, partial(work.run, str(uuid.uuid4()), n, open_run))


def start_dispatch(payload: StartDispatch) -> None:
    """Start a dispatch with N claim agents at once."""

    def open_dispatch(run_id: str, version: dict[str, Any]) -> Any:
        return api.open_dispatch(run_id, payload.n, harness.model_settings(version))

    start_run("A dispatch", payload.n, open_dispatch)


def start_evaluation(payload: StartEvaluation) -> None:
    """Start an evaluation of a set with N claim agents."""

    def open_evaluation(run_id: str, version: dict[str, Any]) -> Any:
        settings = harness.model_settings(version)
        evaluation = payload.model_dump(exclude={"operation"}) | {"round_id": None}
        return api.open_evaluation(run_id, version["version"], settings, evaluation)

    start_run("An evaluation", payload.n, open_evaluation)


def start_round(payload: StartRound) -> None:
    """Open a round and start its first stretch of work, unless a run is going."""
    work.running.take("A round")
    try:
        opened = improver.open_round(payload.started_by)
    except httpx.HTTPError:
        work.running.release()
        raise
    work.running.holder = f"Round {opened['round_no']}"
    stretch = partial(improver.first_stretch, opened)
    start_work(
        work.running.holder, partial(work.work_round, opened["round_id"], stretch)
    )


def decide_proposal(payload: DecideProposal) -> None:
    """Record a handler's decision on a proposal and resume the improver with it."""
    round_id = payload.round_id
    found = improver_api.get_round(round_id)
    work.running.take(f"Round {found['round_no']}")
    decision = payload.model_dump(include={"decision", "reason", "handler"})
    try:
        improver_api.record_proposal_decision(round_id, payload.proposal_id, decision)
    except httpx.HTTPError:
        work.running.release()
        raise
    stretch = partial(improver.go_on, round_id, decision)
    start_work(work.running.holder, partial(work.work_round, round_id, stretch))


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
        case StartDispatch():
            start_dispatch(operation)
        case StartEvaluation():
            start_evaluation(operation)
        case StartRound():
            start_round(operation)
        case DecideProposal():
            decide_proposal(operation)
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
