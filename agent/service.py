"""The UnderCover Agent's service, its entry point beside the command line: it starts
dispatches and evaluations, one run at a time, and picks a claim back up after a
handler's sign-off. Its lines go to uvicorn's log."""

import logging
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Any, Literal

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import api, claim, dispatcher, harness

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """On startup, mark the runs a stop left running as stopped."""
    stopped = api.stop_runs()
    if stopped:
        logger.warning("Marked stopped: %s", ", ".join(stopped))
    yield


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)

running = threading.Lock()
"""Held from a run's start to its end, however it ends, so one run goes at a time."""

resuming: set[str] = set()
"""The claims the service is carrying on after a sign-off, which a dispatch
skips."""


class StartDispatch(BaseModel):
    n: int = Field(ge=1, le=25)


class StartEvaluation(StartDispatch):
    eval_set: Literal["evaluation", "held_out"]
    tiny: bool


OpenRun = Callable[[str, tuple[str, str]], Any]
"""Opens a run in the backend, given its id, and its model and reasoning effort."""


def run(run_id: str, n: int, open_run: OpenRun) -> None:
    """Open the run with the model, work it with the dispatcher and log its lines.
    When the backend fails it, mark it stopped and log why. Either way, let the next
    run start."""
    try:
        work = partial(claim.work, llm=harness.model())
        open_run(run_id, harness.model_settings())
        for line in dispatcher.dispatch(run_id, n, resuming, work):
            logger.info(line)
    except httpx.HTTPError as error:
        logger.error("Run %s stopped: %s", run_id, error)
        api.stop_runs()
    finally:
        running.release()


def start(n: int, open_run: OpenRun, background: BackgroundTasks) -> dict[str, str]:
    """Start a run in the background and return its id, or refuse while one is
    going."""
    if not running.acquire(blocking=False):
        raise HTTPException(409, "A dispatch or evaluation is already running")
    run_id = str(uuid.uuid4())
    background.add_task(run, run_id, n, open_run)
    return {"run_id": run_id}


@app.post("/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(body: StartDispatch, background: BackgroundTasks) -> dict[str, str]:
    """Start a dispatch with N claim agents at once, unless a run is going."""

    def open_dispatch(run_id: str, settings: tuple[str, str]) -> Any:
        return api.open_dispatch(run_id, body.n, settings)

    return start(body.n, open_dispatch, background)


@app.post("/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(
    body: StartEvaluation, background: BackgroundTasks
) -> dict[str, str]:
    """Start an evaluation of a set with N claim agents, unless a run is going."""

    def open_evaluation(run_id: str, settings: tuple[str, str]) -> Any:
        return api.open_evaluation(run_id, body.n, body.eval_set, body.tiny, settings)

    return start(body.n, open_evaluation, background)


def carry_on(claim_id: str) -> None:
    """Carry the claim on in no run, log its line, and stop counting it as being
    resumed."""
    try:
        logger.info(claim.work(claim_id, None))
    finally:
        resuming.discard(claim_id)


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, background: BackgroundTasks) -> None:
    """Pick a claim back up after a handler's sign-off."""
    status = api.get_claim(claim_id)["status"]
    if status != "in_progress":
        raise HTTPException(409, f"Claim {claim_id} is {status}, not in_progress")
    resuming.add(claim_id)
    background.add_task(carry_on, claim_id)
