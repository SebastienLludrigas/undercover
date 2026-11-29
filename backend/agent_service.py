"""The backend's one way to the agent, its AgentCore app: one payload for each
operation, posted to its /invocations at UNDERCOVER_AGENT with the agent's key,
or, when UNDERCOVER_AGENT_RUNTIME holds its runtime's ARN, sent to AgentCore
Runtime with boto3. The starts of runs and rounds pass the agent's answer on, and
the handlers' word on a round or a held claim is a warning when it fails."""

import json
import logging
import os
import uuid
from typing import Any

import boto3
import httpx
from botocore import exceptions as aws
from botocore.config import Config
from fastapi import HTTPException

logger = logging.getLogger(__name__)

TIMEOUT = 10.0
"""How long the backend waits for the agent's answer on the laptop."""

RUNTIME = Config(retries={"total_max_attempts": 1}, connect_timeout=5, read_timeout=20)
"""One attempt at AgentCore Runtime, and how long to wait for it."""

ACCEPTED = {"accepted": True}
NOT_RUNNING = "The agent's service isn't running."
NOT_IN_TIME = (
    "The agent didn't answer in time. Reload the page to see whether it started."
)
CANT_REACH_HTTP = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
CUT_OFF_ON_RUNTIME = (aws.HTTPClientError, aws.IncompleteReadError)


class NotTaken(HTTPException):
    """The agent didn't take the work, with the handler's answer: its refusal as
    a 409, an agent that can't be reached as a 503, or an error answer as a 502."""


def couldnt_take(error: str) -> NotTaken:
    """The 502 for an error answer, with the agent's error."""
    return NotTaken(502, f"The agent couldn't take the work: {error}")


def error_in(body: str) -> str:
    """The agent's error in an error answer, `{"error": ...}`, or the answer."""
    try:
        return json.loads(body)["error"]
    except (json.JSONDecodeError, TypeError, KeyError):
        return body


def client() -> httpx.Client:
    """Return a client for the agent at UNDERCOVER_AGENT, or on port 8080."""
    return httpx.Client(
        base_url=os.getenv("UNDERCOVER_AGENT") or "http://127.0.0.1:8080"
    )


def over_http(payload: dict[str, Any]) -> str:
    """Post a payload to the agent's /invocations with its key, and return the
    whole answer."""
    key = os.getenv("UNDERCOVER_API_KEY") or ""
    headers = {"Authorization": f"Bearer {key}"}
    try:
        with client() as http:
            response = http.post(
                "/invocations", json=payload, headers=headers, timeout=TIMEOUT
            )
    except CANT_REACH_HTTP as error:
        raise NotTaken(503, NOT_RUNNING) from error
    except httpx.TransportError as error:
        raise HTTPException(504, NOT_IN_TIME) from error
    if response.is_error:
        raise couldnt_take(error_in(response.text))
    return response.text


def on_runtime(arn: str, payload: dict[str, Any]) -> str:
    """Send a payload to the agent on AgentCore Runtime, in a session of its own,
    and return the whole answer. A status of 400 or more is an error answer,
    whatever its body says."""
    try:
        response = boto3.client(
            "bedrock-agentcore", config=RUNTIME
        ).invoke_agent_runtime(
            agentRuntimeArn=arn,
            runtimeSessionId=str(uuid.uuid4()),
            payload=json.dumps(payload),
        )
        body = response["response"].read().decode()
    except aws.ConnectionError as error:
        raise NotTaken(503, NOT_RUNNING) from error
    except aws.ClientError as error:
        raise couldnt_take(str(error)) from error
    except CUT_OFF_ON_RUNTIME as error:
        raise HTTPException(504, NOT_IN_TIME) from error
    if response["statusCode"] >= httpx.codes.BAD_REQUEST:
        raise couldnt_take(error_in(body))
    return body


def ask(payload: dict[str, Any]) -> dict[str, Any]:
    """Ask the agent to do an operation, and return its acceptance. Raise NotTaken
    when it didn't take the work, and the 504 when it may have."""
    arn = os.getenv("UNDERCOVER_AGENT_RUNTIME")
    body = on_runtime(arn, payload) if arn else over_http(payload)
    try:
        answer = json.loads(body)
    except json.JSONDecodeError:
        answer = None
    if answer == ACCEPTED:
        return ACCEPTED
    if isinstance(answer, dict) and isinstance(answer.get("refused"), str):
        raise NotTaken(409, answer["refused"])
    raise couldnt_take(body)


def start_dispatch(n: int) -> dict[str, Any]:
    """Ask the agent to start a dispatch with n claim agents at once."""
    return ask({"operation": "start_dispatch", "n": n})


def start_evaluation(n: int, eval_set: str, tiny: bool) -> dict[str, Any]:
    """Ask the agent to start an evaluation of a set, all of it or its tiny
    claims, with n claim agents at once."""
    evaluation = {"n": n, "eval_set": eval_set, "tiny": tiny}
    return ask({"operation": "start_evaluation"} | evaluation)


def start_round(started_by: str) -> dict[str, Any]:
    """Ask the agent to start a round of improvement."""
    return ask({"operation": "start_round", "started_by": started_by})


def decide_proposal(round_id: str, decision: dict[str, Any]) -> dict[str, Any]:
    """Pass a handler's decision on a proposal to the agent, which records it and
    resumes the improver."""
    return ask({"operation": "decide_proposal", "round_id": round_id} | decision)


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
