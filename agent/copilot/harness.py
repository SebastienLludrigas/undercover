"""The Copilot's harness: its model, its state, its graph, where the graph saves
each conversation, and the wrapper that runs each tool one at a time, records its
card and gives a refusal back to the model in words."""

import time
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Annotated, Any, TypedDict, cast

import httpx
from langchain_core.messages import AIMessage, AnyMessage, SystemMessage, ToolMessage
from langchain_core.tools import ToolException
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.prebuilt.tool_node import ToolCallRequest, ToolInvocationError
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import Command
from mcp.shared.exceptions import McpError

from agent import api, harness
from agent.copilot import api as copilot_api
from agent.copilot.tools import COPILOT_TOOLS, KINDS, CopilotContext

COPILOT = {"model": "openai/gpt-6-luna", "reasoning_effort": "low"}
"""The Copilot's model, outside every version of the claim agent's configuration."""

MAX_MODEL_CALLS = 25
"""The most model calls in one turn."""

SHOWN = 2000
"""The most characters of a tool's result a card keeps; the model gets it all."""

INSTRUCTIONS = Path(__file__).with_name("instructions.md")


class CopilotState(TypedDict):
    """What the Copilot's graph keeps for a conversation on its thread: the
    messages, and for the turn its model calls and their cost."""

    messages: Annotated[list[AnyMessage], add_messages]
    model_calls: int
    cost: float


def copilot_model() -> ChatOpenAI:
    """The Copilot's model: GPT-6 Luna at low, or MODEL_NAME at default."""
    return harness.model(COPILOT)


@cache
def instructions() -> str:
    """The Copilot's instructions, read once."""
    return INSTRUCTIONS.read_text()


def who(handler: dict[str, Any]) -> str:
    """The handler the Copilot helps, as the app gives them."""
    can = "can" if handler["can_approve_over_limit"] else "can't"
    return (
        f"You are helping {handler['name']}, {handler['role']}, who {can} sign off "
        "payouts over the limit."
    )


def agent(state: CopilotState, runtime: Runtime[CopilotContext]) -> dict[str, Any]:
    """Call the model with the Copilot's tools, one call at a time, within the
    limit of model calls, and count the call and its cost."""
    if state["model_calls"] >= MAX_MODEL_CALLS:
        raise harness.TooManyModelCalls(
            f"The Copilot made {MAX_MODEL_CALLS} model calls without an answer"
        )
    llm = copilot_model().bind_tools(COPILOT_TOOLS, parallel_tool_calls=False)
    system = f"{instructions()}\n\n{who(runtime.context.handler)}"
    reply = llm.invoke([SystemMessage(system), *state["messages"]])
    return {
        "messages": [reply],
        "model_calls": state["model_calls"] + 1,
        "cost": state["cost"] + harness.model_call(reply)["cost"],
    }


def after_agent(state: CopilotState) -> str:
    """Run the tools the model asked for, or end the turn when it asked for none."""
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else END


def record(context: CopilotContext, kind: str, content: dict[str, Any]) -> None:
    """Record one of the turn's steps with the app."""
    step = {"kind": kind, "content": content}
    copilot_api.record_step(context.sign_in, context.turn_id, step)


def main_input(args: dict[str, Any]) -> str:
    """A tool call's main input, its first argument, such as a claim's id."""
    return str(next(iter(args.values()), ""))


def result_of(outcome: ToolMessage | Command[Any]) -> ToolMessage:
    """The tool's result in what it gave back."""
    if isinstance(outcome, ToolMessage):
        return outcome
    update: dict[str, Any] = outcome.update or {}
    return update["messages"][-1]


def sources_of(message: ToolMessage) -> list[dict[str, Any]]:
    """The files a context-layer answer came from, with their owners."""
    artifact = message.artifact
    return artifact.get("sources", []) if isinstance(artifact, dict) else []


def refused(
    request: ToolCallRequest,
    execute: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
) -> ToolMessage | Command[Any]:
    """Run a tool, giving a refusal by the app, the context layer or the Gateway,
    or invalid arguments, back to the model as the tool's result in words."""
    try:
        return execute(request)
    except McpError as by_gateway:
        reason = f"The Gateway refused the call: {by_gateway}"
    except httpx.HTTPStatusError as by_app:
        reason = api.refusal(by_app)
    except (ToolException, ToolInvocationError) as invalid:
        reason = harness.refusal(invalid)
    call = request.tool_call
    return ToolMessage(
        reason, tool_call_id=call["id"], name=call["name"], status="error"
    )


def carded(
    request: ToolCallRequest,
    execute: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
) -> ToolMessage | Command[Any]:
    """Run one tool call with its card: the call recorded as it starts, then its
    result, done or refused, trimmed, with its sources and the tool's own seconds."""
    context = cast(CopilotContext, request.runtime.context)
    call = request.tool_call
    called = {
        "call_id": call["id"],
        "tool": call["name"],
        "kind": KINDS.get(call["name"], "claims"),
        "input": main_input(call["args"]),
        "args": call["args"],
    }
    record(context, "tool_call", called)
    began = time.monotonic()
    outcome = refused(request, execute)
    seconds = round(time.monotonic() - began, 3)
    message = result_of(outcome)
    result = {
        "call_id": call["id"],
        "status": "refused" if message.status == "error" else "done",
        "content": message.text[:SHOWN],
        "sources": sources_of(message),
        "seconds": seconds,
    }
    record(context, "tool_result", result)
    return outcome


@cache
def copilot_graph() -> harness.Agent:
    """Build the Copilot's graph once per process, with no saver of its own."""
    builder = StateGraph(CopilotState, context_schema=CopilotContext)
    builder.add_node("agent", agent, retry_policy=harness.MODEL_RETRY)
    tools = ToolNode(COPILOT_TOOLS, handle_tool_errors=False, wrap_tool_call=carded)
    builder.add_node("tools", tools)
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", after_agent, ["tools", END])
    builder.add_edge("tools", "agent")
    return builder.compile()


def copilot_graph_with_saver(store: BaseStore | None = None) -> harness.Agent:
    """The Copilot's graph with the process's saver, and its memory if any."""
    update = {"checkpointer": harness.checkpointer(), "store": store}
    return copilot_graph().copy(update=update)
