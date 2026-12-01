"""Asking an AgentCore app to take some work, by one of its two routes: a payload
posted to its /invocations on the laptop, or sent to its runtime on AgentCore
Runtime with boto3, retrying a conflict while Runtime starts or stops the
session. Each caller gives the words a handler gets when the app doesn't take
the work, and the work the app undoes then."""

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import boto3
import httpx
from botocore import exceptions as aws
from botocore.config import Config
from fastapi import HTTPException
from sqlalchemy import Connection

TIMEOUT = 10.0
"""How long the backend waits for an app's answer on the laptop."""

CONNECT, READ = 2, 15
"""How long a try at AgentCore Runtime waits to connect and to read."""

RUNTIME = Config(
    retries={"total_max_attempts": 1}, connect_timeout=CONNECT, read_timeout=READ
)
"""One attempt at AgentCore Runtime each try."""

BUDGET = 25.0
"""How long a call to AgentCore Runtime may take in all, inside the app's 30
seconds on Lambda."""

WAITS = (1.0, 2.0, 4.0)
"""The waits before each retry of a conflict."""

CONFLICT = "RetryableConflictException"
"""Runtime's answer while it starts or stops the session, before the call
reaches the app."""

clock = time.monotonic
sleep = time.sleep

ACCEPTED = {"accepted": True}
CANT_REACH_HTTP = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
CUT_OFF_ON_RUNTIME = (aws.HTTPClientError, aws.IncompleteReadError)


@dataclass(frozen=True)
class Words:
    """What a handler is told when an app doesn't take the work: an app that
    can't be reached, one whose answer may have come too late, and the start of
    an error answer's message."""

    not_running: str
    not_in_time: str
    couldnt_take: str


class NotTaken(HTTPException):
    """The app didn't take the work, with the handler's answer: its refusal as a
    409, an app that can't be reached as a 503, or an error answer as a 502."""


def couldnt_take(words: Words, error: object) -> NotTaken:
    """The 502 for an error answer, with the app's error."""
    return NotTaken(502, f"{words.couldnt_take}: {error}")


def error_in(body: str) -> str:
    """The app's error in an error answer, `{"error": ...}`, or the answer."""
    try:
        return json.loads(body)["error"]
    except (json.JSONDecodeError, TypeError, KeyError):
        return body


def over_http(
    http: httpx.Client, payload: dict[str, Any], headers: dict[str, str], words: Words
) -> str:
    """Post a payload to an app's /invocations, and return the whole answer."""
    try:
        with http:
            response = http.post(
                "/invocations", json=payload, headers=headers, timeout=TIMEOUT
            )
    except CANT_REACH_HTTP as error:
        raise NotTaken(503, words.not_running) from error
    except httpx.TransportError as error:
        raise HTTPException(504, words.not_in_time) from error
    if response.is_error:
        raise couldnt_take(words, error_in(response.text))
    return response.text


def quiet_botocore() -> None:
    """Keep botocore's logger at INFO or above, whatever the app's own logging,
    since its DEBUG lines hold a request's payload."""
    botocore_logger = logging.getLogger("botocore")
    if botocore_logger.getEffectiveLevel() < logging.INFO:
        botocore_logger.setLevel(logging.INFO)


def sent(arn: str, session: str, payload: dict[str, Any]) -> tuple[int, str]:
    """Send a payload to a runtime in a session, and return the answer's status
    and body."""
    quiet_botocore()
    response = boto3.client("bedrock-agentcore", config=RUNTIME).invoke_agent_runtime(
        agentRuntimeArn=arn, runtimeSessionId=session, payload=json.dumps(payload)
    )
    return response["statusCode"], response["response"].read().decode()


def retried(error: aws.ClientError, started: float, wait: float) -> bool:
    """Whether to retry after an error: a conflict, when another try after the
    wait can still end within the budget."""
    if error.response.get("Error", {}).get("Code") != CONFLICT:
        return False
    return clock() - started + wait + CONNECT + READ <= BUDGET


def on_runtime(arn: str, session: str, payload: dict[str, Any], words: Words) -> str:
    """Send a payload to an app on AgentCore Runtime, in the session given, and
    return the whole answer. A conflict is retried after each of WAITS while
    another try can still end within BUDGET. A status of 400 or more is an error
    answer, whatever its body says."""
    started = clock()
    waits = iter(WAITS)
    while True:
        try:
            status, body = sent(arn, session, payload)
            break
        except aws.ConnectionError as error:
            raise NotTaken(503, words.not_running) from error
        except aws.ClientError as error:
            wait = next(waits, None)
            if wait is None or not retried(error, started, wait):
                raise couldnt_take(words, error) from error
            sleep(wait)
        except CUT_OFF_ON_RUNTIME as error:
            raise HTTPException(504, words.not_in_time) from error
    if status >= httpx.codes.BAD_REQUEST:
        raise couldnt_take(words, error_in(body))
    return body


def accepted(body: str, words: Words) -> dict[str, Any]:
    """The app's acceptance in its answer. Raise NotTaken for its refusal, as a
    409, or for an answer that is neither, as a 502."""
    try:
        answer = json.loads(body)
    except json.JSONDecodeError:
        answer = None
    if answer == ACCEPTED:
        return ACCEPTED
    if isinstance(answer, dict) and isinstance(answer.get("refused"), str):
        raise NotTaken(409, answer["refused"])
    raise couldnt_take(words, body)


def hand_over(
    db: Connection, ask: Callable[[], object], undo: Callable[[str], object]
) -> None:
    """Ask an app to do the work just committed. When it doesn't take it, undo
    the work with the handler's answer as the reason, commit, and pass the answer
    on. An answer that may have come too late leaves the work as it is."""
    try:
        ask()
    except NotTaken as error:
        with db.begin():
            undo(error.detail)
        raise
