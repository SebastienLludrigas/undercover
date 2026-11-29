"""The work the AgentCore app's operations start: a run with the dispatcher, a
stretch of a round with the improver, and a paused claim's resume. The app keeps
one run or round at a time; while each works, the agent tells the app every
minute. Its lines go to uvicorn's log."""

import logging
from collections.abc import Callable
from functools import partial
from typing import Any

import httpx
from langchain_core.exceptions import ModelError
from openai import OpenAIError

from agent import api, claim, dispatcher, harness, heartbeat, improver_api

logger = logging.getLogger("uvicorn.error")

RUN_FAILED = "The run's work stopped on an unexpected error"
"""Why a run stops when its work ends on an error the agent doesn't expect."""

ROUND_FAILED = "The round's work stopped on an unexpected error"
"""Why a round stops when its stretch ends on an error the agent doesn't
expect."""


class Refused(Exception):
    """Work the agent won't take, with the reason the caller is given."""


def run(found: dict[str, Any]) -> None:
    """Work a running run with the dispatcher, with claim agents built from its
    version, telling the app while it works, and log its lines. However it ends,
    stop the run alone if it's still running, with why: the backend's error, or
    RUN_FAILED."""
    run_id = found["run_id"]
    reason = RUN_FAILED
    with heartbeat.beating(lambda: api.run_heartbeat(run_id)):
        try:
            version = api.get_version(found["version"])
            work = partial(claim.work, llm=harness.model(version), version=version)
            for line in dispatcher.dispatch(run_id, found["n"], work):
                logger.info(line)
        except httpx.HTTPError as error:
            logger.error("Run %s stopped: %s", run_id, error)
            reason = str(error)
        finally:
            api.stop_run(run_id, reason)


def work_round(round_id: str, stretch: Callable[[], None]) -> None:
    """Do a stretch of a round's work, telling the app while it works. However it
    ends, stop the round if the stretch left it working rather than waiting or
    finished, with why: the backend's or the model's error, or ROUND_FAILED."""
    reason = ROUND_FAILED
    with heartbeat.beating(lambda: improver_api.round_heartbeat(round_id)):
        try:
            stretch()
        except (httpx.HTTPError, OpenAIError, ModelError) as error:
            logger.error("Round %s stopped: %s", round_id, error)
            reason = str(error)
        finally:
            improver_api.stop_working_round(round_id, reason)


def resume(claim_id: str) -> None:
    """Resume a paused claim with its handler's answer, telling the app while it
    works, and log its line."""
    with heartbeat.beating(lambda: api.resume_heartbeat(claim_id)):
        logger.info(claim.resume(claim_id))
