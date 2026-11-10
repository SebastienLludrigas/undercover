"""The UnderCover Agent's service, its entry point beside the command line: it starts
dispatches, one run at a time, and picks a claim back up after a handler's sign-off.
Its lines go to uvicorn's log."""

import logging
import threading
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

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


def run_dispatch(run_id: str, n: int) -> None:
    """Open the dispatch with the model, work it with the dispatcher and log its
    lines. When the backend fails it, mark it stopped and log why. Either way, let
    the next run start."""
    try:
        work = partial(claim.work, llm=harness.model())
        name, effort = harness.model_settings()
        api.open_dispatch(run_id, n, name, effort)
        for line in dispatcher.dispatch(run_id, n, resuming, work):
            logger.info(line)
    except httpx.HTTPError as error:
        logger.error("Dispatch %s stopped: %s", run_id, error)
        api.stop_runs()
    finally:
        running.release()


@app.post("/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(body: StartDispatch, background: BackgroundTasks) -> dict[str, str]:
    """Start a dispatch with N claim agents at once, unless a run is going."""
    if not running.acquire(blocking=False):
        raise HTTPException(409, "A dispatch or evaluation is already running")
    run_id = str(uuid.uuid4())
    background.add_task(run_dispatch, run_id, body.n)
    return {"run_id": run_id}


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
