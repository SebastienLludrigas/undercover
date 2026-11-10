"""The backend's one way to the agent's service: its address, `resume_claim` and
the starts of its runs."""

import logging
import os
from typing import Any

import httpx
from fastapi import HTTPException

logger = logging.getLogger(__name__)


def client() -> httpx.Client:
    """Return a client for the agent's service at UNDERCOVER_AGENT, or on port 8002."""
    return httpx.Client(
        base_url=os.getenv("UNDERCOVER_AGENT") or "http://127.0.0.1:8002"
    )


def resume_claim(claim_id: str) -> None:
    """Ask the agent's service to pick a claim back up after a sign-off. When it
    can't, the claim stays in progress for the agent's next run."""
    try:
        with client() as http:
            http.post(f"/claims/{claim_id}/resume").raise_for_status()
    except httpx.HTTPError as error:
        logger.warning("The agent's service didn't pick up %s: %s", claim_id, error)


def start_run(path: str, body: dict[str, Any]) -> dict[str, Any]:
    """Ask the agent's service to start a run, and return its run id. Its 409 comes
    back as a 409 with its message, and a service that can't be reached as a 503."""
    try:
        with client() as http:
            response = http.post(path, json=body)
    except httpx.TransportError as error:
        raise HTTPException(503, "The agent's service isn't running.") from error
    if response.status_code == httpx.codes.CONFLICT:
        raise HTTPException(response.status_code, response.json()["detail"])
    response.raise_for_status()
    return response.json()


def start_dispatch(n: int) -> dict[str, Any]:
    """Ask the agent's service to start a dispatch with n claim agents at once."""
    return start_run("/dispatches", {"n": n})


def start_evaluation(n: int, eval_set: str, tiny: bool) -> dict[str, Any]:
    """Ask the agent's service to start an evaluation of a set, all of it or its
    tiny claims, with n claim agents at once."""
    return start_run("/evaluations", {"n": n, "eval_set": eval_set, "tiny": tiny})
