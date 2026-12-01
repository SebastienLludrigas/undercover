"""The backend's one way to the agent, its AgentCore app: one payload for each
operation, posted to its /invocations at UNDERCOVER_AGENT with the agent's key,
or, when UNDERCOVER_AGENT_RUNTIME holds its runtime's ARN, sent to AgentCore
Runtime with boto3. The work the app hands over passes the agent's answer on, and
the handlers' word on a round or a held claim is a warning when it fails."""

import logging
import os
import uuid
from typing import Any

import httpx
from fastapi import HTTPException

from backend import invocations

logger = logging.getLogger(__name__)

WORDS = invocations.Words(
    not_running="The agent's service isn't running.",
    not_in_time=(
        "The agent didn't answer in time. Reload the page to see whether it started."
    ),
    couldnt_take="The agent couldn't take the work",
)


def client() -> httpx.Client:
    """Return a client for the agent at UNDERCOVER_AGENT, or on port 8080."""
    return httpx.Client(
        base_url=os.getenv("UNDERCOVER_AGENT") or "http://127.0.0.1:8080"
    )


def ask(payload: dict[str, Any]) -> dict[str, Any]:
    """Ask the agent to do an operation, on the laptop with its key as a bearer
    token, or on AgentCore Runtime in a session of its own, and return its
    acceptance. Raise NotTaken when it didn't take the work, and the 504 when it
    may have."""
    arn = os.getenv("UNDERCOVER_AGENT_RUNTIME")
    if arn:
        body = invocations.on_runtime(arn, str(uuid.uuid4()), payload, WORDS)
    else:
        key = os.getenv("UNDERCOVER_API_KEY") or ""
        headers = {"Authorization": f"Bearer {key}"}
        body = invocations.over_http(client(), payload, headers, WORDS)
    return invocations.accepted(body, WORDS)


def work_run(run_id: str) -> None:
    """Ask the agent to work a running run, a dispatch or an evaluation."""
    ask({"operation": "work_run", "run_id": run_id})


def work_round(round_id: str) -> None:
    """Ask the agent to start an open round's work."""
    ask({"operation": "work_round", "round_id": round_id})


def carry_round_on(round_id: str, proposal_id: int) -> None:
    """Ask the agent to carry a round on from a handler's review of its proposal."""
    payload = {"round_id": round_id, "proposal_id": proposal_id}
    ask({"operation": "carry_round_on"} | payload)


def stop_round(round_id: str) -> None:
    """Tell the agent a round was stopped. When that fails, the improver still
    finds the round stopped before its next model call."""
    try:
        ask({"operation": "stop_round", "round_id": round_id})
    except HTTPException as error:
        logger.warning("The agent didn't hear %s stopped: %s", round_id, error.detail)


def resume_claim(claim_id: str) -> None:
    """Ask the agent to resume a claim a handler answered. However that goes, the
    handler's answer stands, so a failure is a warning naming the claim."""
    try:
        ask({"operation": "resume_claim", "claim_id": claim_id})
    except HTTPException as error:
        logger.warning("The agent didn't resume %s: %s", claim_id, error.detail)
