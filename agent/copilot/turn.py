"""A turn's workflow: run the Copilot's graph on the handler's message, or carry
a paused turn on with the handler's answer on its card, on the conversation's
thread; then tell the app the turn paused, naming the claim, ended, with its
answer, model calls, cost and seconds, or failed, with a short line on why. A
refusal by the app of any of these ends the work there, after one try to fail
the turn."""

import logging
import time
from typing import Any

import httpx
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from agent import api, harness
from agent.copilot import api as copilot_api
from agent.copilot import harness as copilot_harness
from agent.copilot.harness import CopilotState
from agent.copilot.tools import CopilotContext

logger = logging.getLogger("uvicorn.error")

LEFT_UNRUN = "This didn't run: the turn stopped before it finished"

NO_CONFIRMATION = "No confirmation is waiting"


def context(sign_in: str, conversation_id: str, turn_id: int) -> CopilotContext:
    """The Copilot's context for a turn: the handler as the app gives them for
    the sign-in, and the route to the context layer, read as the turn starts."""
    return CopilotContext(
        sign_in=sign_in,
        handler=copilot_api.get_signed_in_handler(sign_in),
        conversation_id=conversation_id,
        turn_id=turn_id,
        route=harness.claim_route(),
    )


def config(conversation_id: str) -> RunnableConfig:
    """Run on the conversation's thread, one tool at a time, traced in its session."""
    return {
        "configurable": {"thread_id": conversation_id},
        "max_concurrency": 1,
        "callbacks": harness.tracing(),
        "metadata": {"langfuse_session_id": conversation_id},
    }


def unanswered(messages: list[AnyMessage]) -> list[ToolMessage]:
    """An answer for each tool call the last reply asked for that has no result,
    so the model's history stays whole after a turn that stopped partway."""
    asked = [(at, m) for at, m in enumerate(messages) if isinstance(m, AIMessage)]
    if not asked:
        return []
    at, last = asked[-1]
    later = messages[at + 1 :]
    answered = {m.tool_call_id for m in later if isinstance(m, ToolMessage)}
    return [
        ToolMessage(LEFT_UNRUN, tool_call_id=call["id"], name=call["name"])
        for call in last.tool_calls
        if call["id"] not in answered
    ]


def opening(saved: list[AnyMessage], message: str) -> CopilotState:
    """A new turn's input: the handler's message, after an answer for any call
    left without one, with the turn's counts, sign-off, criteria and notes
    emptied."""
    messages = [*unanswered(saved), HumanMessage(message)]
    return {
        "messages": messages,
        "model_calls": 0,
        "cost": 0.0,
        "confirming": {},
        "criteria": "",
        "remembered": "",
    }


def start(context: CopilotContext, message: str) -> None:
    """Take a turn on the handler's message."""
    graph = copilot_harness.copilot_graph_with_saver()
    saved = graph.get_state(config(context.conversation_id)).values
    work(context, opening(saved.get("messages", []), message))


def carry_on(context: CopilotContext, answer: str, changed: bool) -> None:
    """Carry a paused turn on with the handler's answer on its card, or fail the
    turn when the conversation's thread isn't paused."""
    graph = copilot_harness.copilot_graph_with_saver()
    if not graph.get_state(config(context.conversation_id)).interrupts:
        give_up(context, NO_CONFIRMATION, 0.0)
        return
    work(context, Command(resume={"answer": answer, "changed": changed}))


def ended(context: CopilotContext, seconds: float) -> None:
    """Tell the app the turn paused on a confirmation, naming the claim, or ended,
    with the last reply as its answer."""
    graph = copilot_harness.copilot_graph_with_saver()
    snapshot = graph.get_state(config(context.conversation_id))
    if snapshot.interrupts:
        claim_id = snapshot.interrupts[0].value["claim_id"]
        copilot_api.pause_turn(context.sign_in, context.turn_id, claim_id, seconds)
        return
    state = snapshot.values
    body = {
        "answer": state["messages"][-1].text,
        "model_calls": state["model_calls"],
        "cost": state["cost"],
        "seconds": seconds,
    }
    copilot_api.finish_turn(context.sign_in, context.turn_id, body)


def give_up(context: CopilotContext, reason: str, seconds: float) -> None:
    """Fail the turn with why, once. A failure the app refuses is a warning."""
    try:
        copilot_api.fail_turn(context.sign_in, context.turn_id, reason, seconds)
    except httpx.HTTPStatusError as refused:
        logger.warning(
            "Turn %s wasn't failed: %s", context.turn_id, api.refusal(refused)
        )


def short(raised: Exception) -> str:
    """Why a turn failed, in a line: our own limit's words, or the error's kind
    and first line."""
    line = str(raised).splitlines()[0] if str(raised) else ""
    if isinstance(raised, harness.TooManyModelCalls):
        return line
    return f"{type(raised).__name__}: {line}"


def work(context: CopilotContext, given: CopilotState | Command[Any]) -> None:
    """Run the graph on the conversation's thread in a timed stretch, then tell
    the app how the turn went. Any error fails the turn, since a turn left
    working would read as stopped only after 20 minutes. The graph has the
    handler's memory when the Copilot has one."""
    graph = copilot_harness.copilot_graph_with_saver(copilot_harness.memory_store())
    began = time.monotonic()
    try:
        for _ in graph.stream(
            given,
            config(context.conversation_id),
            context=context,
            stream_mode="updates",
            durability="sync",
        ):
            pass
        ended(context, round(time.monotonic() - began, 3))
    except httpx.HTTPStatusError as refused:
        give_up(context, api.refusal(refused), round(time.monotonic() - began, 3))
    except Exception as raised:
        give_up(context, short(raised), round(time.monotonic() - began, 3))
