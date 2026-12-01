"""The UnderCover Copilot as an AgentCore app. It takes the app's payloads, a
health check, a handler's turn or their answer on a confirmation card, checks the
sign-in and the turn with the app, and starts the turn's work on a thread of its
own, which the AgentCore app's /ping reports as busy until it ends. It asks for no
key: the sign-in is the handler's, which the app checks on every request."""

import logging
import os
import random
import threading
from collections.abc import Callable
from functools import cache, partial
from typing import Annotated, Any, Literal

import httpx
import psycopg
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from starlette.exceptions import HTTPException

from agent import api, credentials, harness
from agent.copilot import api as copilot_api
from agent.copilot import turn
from agent.copilot.tools import CopilotContext

logger = logging.getLogger("uvicorn.error")

app = BedrockAgentCoreApp()

ACCEPTED = {"accepted": True}

SETTINGS = ["OPENROUTER_API_KEY", "DATABASE_URL"]
"""The settings the Copilot fetches from Identity on Runtime. It has no agent's
key."""

ConversationId = Annotated[
    str, Field(min_length=33, max_length=100, pattern=r"^[A-Za-z0-9-]+$")
]


class Operation(BaseModel):
    """A payload: its operation and that operation's inputs, each required, of its
    type and none extra."""

    model_config = ConfigDict(strict=True, extra="forbid")


class Health(Operation):
    operation: Literal["health"]


class Turn(Operation):
    operation: Literal["turn"]
    conversation_id: ConversationId
    turn_id: int
    message: str
    sign_in: str


class Answer(Operation):
    operation: Literal["answer"]
    conversation_id: ConversationId
    turn_id: int
    answer: Literal["sign_off", "cancel"]
    changed: bool
    sign_in: str


Payload = Annotated[Health | Turn | Answer, Field(discriminator="operation")]
PAYLOAD = TypeAdapter[Payload](Payload)


class Refused(Exception):
    """A turn the Copilot won't take, with the reason the app is given."""


@cache
def ready() -> None:
    """Get the Copilot ready, once in the process: on Runtime, a random state of
    its own and its settings from Identity; then the pool when there is a
    DATABASE_URL."""
    if credentials.on_runtime():
        random.seed()
        credentials.fetch(SETTINGS)
    if os.getenv("DATABASE_URL"):
        harness.pool()


READY = threading.Lock()
NOT_READY = (
    RuntimeError,
    ValueError,
    httpx.HTTPError,
    psycopg.Error,
    BotoCoreError,
    ClientError,
)


def get_ready() -> None:
    """Get the Copilot ready, or answer 503 and try again on the next request."""
    with READY:
        try:
            ready()
        except NOT_READY as error:
            message = f"The Copilot couldn't get ready: {error}"
            raise HTTPException(503, message) from error


def read(payload: Any) -> Payload:
    """Read a payload as its operation, or answer 400 with what's wrong, in words
    that never hold the sign-in or the message."""
    try:
        return PAYLOAD.validate_python(payload)
    except ValidationError as error:
        raise HTTPException(400, wrong(error)) from error


def wrong(error: ValidationError) -> str:
    """What's wrong with a payload, in words: each input with its error."""
    return "; ".join(
        f"{found['loc'][-1]}: {found['msg']}" if found["loc"] else found["msg"]
        for found in error.errors()
    )


WORKING: set[str] = set()
"""The conversations with a turn working in this process."""

WORKING_LOCK = threading.Lock()


def checked(payload: Turn | Answer) -> CopilotContext:
    """The turn's context, once the app has said who is signed in and found the
    conversation for them, with this turn its latest and working; else refuse."""
    context = turn.context(payload.sign_in, payload.conversation_id, payload.turn_id)
    found = copilot_api.get_conversation(payload.sign_in, payload.conversation_id)
    latest = found["turns"][-1]
    if latest["turn_id"] != payload.turn_id or latest["status"] != "working":
        raise Refused(
            f"Turn {payload.turn_id} isn't the conversation's latest working turn"
        )
    return context


def start_work(conversation_id: str, job: Callable[[], None]) -> None:
    """Run a turn's work on a thread of its own, one turn at a time in a
    conversation, which /ping reports as busy until it ends, however it ends."""
    with WORKING_LOCK:
        if conversation_id in WORKING:
            raise Refused(f"Conversation {conversation_id} has a turn still working")
        WORKING.add(conversation_id)
    task_id = app.add_async_task(f"Conversation {conversation_id}")

    def go() -> None:
        try:
            job()
        finally:
            with WORKING_LOCK:
                WORKING.discard(conversation_id)
            app.complete_async_task(task_id)

    threading.Thread(target=go, name=f"Conversation {conversation_id}").start()


def operate(operation: Payload) -> dict[str, bool]:
    """Do an operation: answer a health check, or start a turn's work, a new
    message's or a paused turn carried on with the handler's answer."""
    if isinstance(operation, Health):
        return {"healthy": True}
    context = checked(operation)
    if isinstance(operation, Turn):
        job = partial(turn.start, context, operation.message)
    else:
        job = partial(turn.carry_on, context, operation.answer, operation.changed)
    start_work(operation.conversation_id, job)
    return ACCEPTED


@app.entrypoint
def invoke(payload: Any) -> dict[str, Any]:
    """Take one payload from the app: get ready, read its operation and do it. The
    answer is `{"healthy": true}`, `{"accepted": true}` once the turn's work has
    started, or `{"refused": <reason>}`, the app's own refusals included; an app
    the Copilot can't reach is a 503."""
    get_ready()
    operation = read(payload)
    try:
        return operate(operation)
    except Refused as refusal:
        return {"refused": str(refusal)}
    except httpx.HTTPStatusError as refusal:
        return {"refused": api.refusal(refusal)}
    except httpx.TransportError as error:
        raise HTTPException(503, f"The Copilot can't reach the app: {error}") from error
