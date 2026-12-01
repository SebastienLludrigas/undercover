"""The backend's one way to the UnderCover Copilot, its AgentCore app: a handler's
turn or answer to a confirmation, posted to the app at
UNDERCOVER_COPILOT with no key, or, when UNDERCOVER_COPILOT_RUNTIME holds its
runtime's ARN, sent to AgentCore Runtime in the conversation's session. Each
payload carries the handler's sign-in, with which the Copilot works."""

import os
from typing import Any

import httpx

from backend import invocations

WORDS = invocations.Words(
    not_running="The Copilot isn't running.",
    not_in_time=(
        "The Copilot didn't answer in time. Reload the page to see whether it started."
    ),
    couldnt_take="The Copilot couldn't take the turn",
)


def client() -> httpx.Client:
    """Return a client for the Copilot at UNDERCOVER_COPILOT, or on port 8081."""
    return httpx.Client(
        base_url=os.getenv("UNDERCOVER_COPILOT") or "http://127.0.0.1:8081"
    )


def ask(payload: dict[str, Any]) -> dict[str, Any]:
    """Ask the Copilot to take a turn or an answer, in its conversation's session
    on AgentCore Runtime, and return its acceptance. Raise NotTaken when it
    didn't take it, and the 504 when it may have."""
    arn = os.getenv("UNDERCOVER_COPILOT_RUNTIME")
    if arn:
        session = payload["conversation_id"]
        body = invocations.on_runtime(arn, session, payload, WORDS)
    else:
        body = invocations.over_http(client(), payload, {}, WORDS)
    return invocations.accepted(body, WORDS)


def take_turn(conversation_id: str, turn_id: int, message: str, sign_in: str) -> None:
    """Hand the Copilot a handler's message as a turn of the conversation."""
    ids = {"conversation_id": conversation_id, "turn_id": turn_id}
    ask({"operation": "turn"} | ids | {"message": message, "sign_in": sign_in})


def carry_on(
    conversation_id: str, turn_id: int, answer: str, changed: bool, sign_in: str
) -> None:
    """Hand the Copilot the handler's answer to a turn's confirmation."""
    ids = {"conversation_id": conversation_id, "turn_id": turn_id}
    said = {"answer": answer, "changed": changed, "sign_in": sign_in}
    ask({"operation": "answer"} | ids | said)
