"""The work the AgentCore app's operations start: a run with the dispatcher, a
stretch of a round with the improver, and a paused claim's resume. One run or
stretch goes at a time; a resume goes beside them. Its lines go to uvicorn's
log."""

import logging
import threading
from collections.abc import Callable
from functools import partial
from typing import Any

import httpx
from langchain_core.exceptions import ModelError
from openai import OpenAIError

from agent import api, claim, dispatcher, harness, heartbeat, improver_api

logger = logging.getLogger("uvicorn.error")


class Refused(Exception):
    """Work the agent won't take, with the reason the caller is given."""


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
            raise Refused(f"{self.holder} is running")
        self.holder = holder

    def release(self) -> None:
        """Let the next run or stretch of work start."""
        self.lock.release()


running = OneRun()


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


def resume(claim_id: str) -> None:
    """Resume a paused claim with its handler's answer, telling the app while it
    works, and log its line."""
    with heartbeat.beating(lambda: api.resume_heartbeat(claim_id)):
        logger.info(claim.resume(claim_id))
