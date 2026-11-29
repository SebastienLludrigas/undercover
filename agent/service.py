"""The UnderCover Agent's service, its entry point beside the command line: it starts
dispatches, evaluations and rounds of improvement, one at a time, resumes a round
on a handler's decision, and resumes a paused claim on a handler's answer, beside
any run. Its lines go to uvicorn's log."""

import logging
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Any, Literal

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from langchain_core.exceptions import ModelError
from openai import OpenAIError
from pydantic import BaseModel, Field

from agent import (
    api,
    claim,
    dispatcher,
    handler_answer,
    harness,
    heartbeat,
    improver,
    improver_api,
)

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Refuse to start without the agent's API key. On startup, mark the runs a
    stop left running as stopped."""
    api.api_key()
    stopped = api.stop_runs()
    if stopped:
        logger.warning("Marked stopped: %s", ", ".join(stopped))
    yield


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)


class OneRun:
    """The one-run lock: held from a run's start to its end, however it ends, and
    for each stretch of a round's work, so one goes at a time. It keeps what holds
    it, so a refusal names it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.holder = ""

    def take(self, holder: str) -> None:
        """Hold the lock for `holder`, or refuse while something else holds it."""
        if not self.lock.acquire(blocking=False):
            raise HTTPException(409, f"{self.holder} is running")
        self.holder = holder

    def release(self) -> None:
        """Let the next run or stretch of work start."""
        self.lock.release()


running = OneRun()


class StartDispatch(BaseModel):
    n: int = Field(ge=1, le=25)


class StartEvaluation(StartDispatch):
    eval_set: Literal["evaluation", "held_out"]
    tiny: bool


class StartRound(BaseModel):
    started_by: str = Field(min_length=1)


class ProposalDecision(BaseModel):
    proposal_id: int
    decision: Literal["approve", "reject"]
    reason: str
    handler: str = Field(min_length=1)


OpenRun = Callable[[str, dict[str, Any]], Any]
"""Opens a run in the backend, given its id and the version it works with."""


def run(run_id: str, n: int, open_run: OpenRun) -> None:
    """Open the run on the current version, work it with the dispatcher with claim
    agents built from that version, and log its lines. When the backend fails it,
    mark it stopped and log why. Either way, let the next run start."""
    try:
        version = api.get_current_version()
        open_run(run_id, version)
        llm = harness.model(version)
        work = partial(claim.work, llm=llm, version=version)
        for line in dispatcher.dispatch(run_id, n, work):
            logger.info(line)
    except httpx.HTTPError as error:
        logger.error("Run %s stopped: %s", run_id, error)
        api.stop_runs()
    finally:
        running.release()


def start(
    n: int, open_run: OpenRun, background: BackgroundTasks, holder: str
) -> dict[str, str]:
    """Start a run in the background and return its id, or refuse while one is
    going."""
    running.take(holder)
    run_id = str(uuid.uuid4())
    background.add_task(run, run_id, n, open_run)
    return {"run_id": run_id}


@app.post("/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(body: StartDispatch, background: BackgroundTasks) -> dict[str, str]:
    """Start a dispatch with N claim agents at once, unless a run is going."""

    def open_dispatch(run_id: str, version: dict[str, Any]) -> Any:
        return api.open_dispatch(run_id, body.n, harness.model_settings(version))

    return start(body.n, open_dispatch, background, "A dispatch")


@app.post("/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(
    body: StartEvaluation, background: BackgroundTasks
) -> dict[str, str]:
    """Start an evaluation of a set with N claim agents, unless a run is going."""

    def open_evaluation(run_id: str, version: dict[str, Any]) -> Any:
        settings = harness.model_settings(version)
        evaluation = body.model_dump() | {"round_id": None}
        return api.open_evaluation(run_id, version["version"], settings, evaluation)

    return start(body.n, open_evaluation, background, "An evaluation")


def refused(refusal: httpx.HTTPStatusError) -> HTTPException:
    """The backend's refusal, passed on to the caller."""
    return HTTPException(
        refusal.response.status_code, refusal.response.json()["detail"]
    )


def work_round(round_id: str, stretch: Callable[[], None]) -> None:
    """Do a stretch of a round's work, logging why when the backend or the model
    fails it. However it ends, let the next run start, then stop the round if the
    stretch left it working rather than waiting or finished."""
    try:
        stretch()
    except (httpx.HTTPError, OpenAIError, ModelError) as error:
        logger.error("Round stopped: %s", error)
    finally:
        running.release()
        improver_api.stop_working_round(round_id)


@app.post("/rounds", operation_id="start_round", status_code=202)
def start_round(body: StartRound, background: BackgroundTasks) -> dict[str, str]:
    """Open a round and start its first stretch of work, unless a run is going."""
    running.take("A round")
    try:
        opened = improver.open_round(body.started_by)
    except httpx.HTTPStatusError as refusal:
        running.release()
        raise refused(refusal) from refusal
    except httpx.HTTPError:
        running.release()
        raise
    running.holder = f"Round {opened['round_no']}"
    stretch = partial(improver.first_stretch, opened)
    background.add_task(work_round, opened["round_id"], stretch)
    return {"round_id": opened["round_id"]}


@app.post(
    "/rounds/{round_id}/decision", operation_id="decide_proposal", status_code=202
)
def decide_proposal(
    round_id: str, body: ProposalDecision, background: BackgroundTasks
) -> dict[str, str]:
    """Record a handler's decision on a proposal and resume the improver with it."""
    found = improver_api.get_round(round_id)
    running.take(f"Round {found['round_no']}")
    decision = body.model_dump(exclude={"proposal_id"})
    try:
        improver_api.record_proposal_decision(round_id, body.proposal_id, decision)
    except httpx.HTTPStatusError as refusal:
        running.release()
        raise refused(refusal) from refusal
    except httpx.HTTPError:
        running.release()
        raise
    stretch = partial(improver.go_on, round_id, decision)
    background.add_task(work_round, round_id, stretch)
    return {"round_id": round_id}


@app.post("/rounds/{round_id}/stop", operation_id="stop_round", status_code=202)
def stop_round(round_id: str) -> None:
    """Hear that a round was stopped: the backend refuses its next work."""
    logger.info("Round %s stopped", round_id)


def resume(claim_id: str) -> None:
    """Resume a paused claim with its handler's answer, telling the app while it
    works, and log its line."""
    with heartbeat.beating(lambda: api.resume_heartbeat(claim_id)):
        logger.info(claim.resume(claim_id))


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, background: BackgroundTasks) -> None:
    """Resume a paused claim with its handler's answer, beside any run."""
    try:
        found = api.get_claim(claim_id)
        if not harness.paused(found):
            raise HTTPException(409, f"Claim {claim_id} isn't paused")
        answer = handler_answer.answer_of(found)
        if answer is None:
            raise HTTPException(409, f"Claim {claim_id} is waiting for sign-off")
        if answer["answer"] == "sent_back":
            api.take_sent_back_claim(claim_id, None)
    except httpx.HTTPStatusError as refusal:
        raise refused(refusal) from refusal
    background.add_task(resume, claim_id)
