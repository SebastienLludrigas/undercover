"""The Copilot's harness: its model, its state, its graph, where the graph saves
each conversation, the wrapper that runs each tool one at a time, records its
card and gives a refusal back to the model in words, the sign-off in four
nodes: checked in code, confirmed by the handler on a card, then signed off or
canceled, and the memory of each handler: looked up as a turn starts, saved as it
ends."""

import logging
import os
import time
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Annotated, Any, TypedDict, cast

import boto3
import httpx
from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.tools import ToolException
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.prebuilt.tool_node import ToolCallRequest, ToolInvocationError
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import Command, interrupt
from mcp.shared.exceptions import McpError

from agent import api, harness
from agent.copilot import api as copilot_api
from agent.copilot.tools import COPILOT_TOOLS, KINDS, SIGN_OFF, CopilotContext
from agent.tools import text

logger = logging.getLogger("uvicorn.error")

COPILOT = {"model": "openai/gpt-6-luna", "reasoning_effort": "low"}
"""The Copilot's model, outside every version of the claim agent's configuration."""

MAX_MODEL_CALLS = 25
"""The most model calls in one turn."""

SHOWN = 2000
"""The most characters of a tool's result a card keeps; the model gets it all."""

INSTRUCTIONS = Path(__file__).with_name("instructions.md")


class CopilotState(TypedDict):
    """What the Copilot's graph keeps for a conversation on its thread: the
    messages, and for the turn its model calls and their cost, the sign-off it's
    confirming, the success criteria's answer once worked out and the notes
    remembered about the handler, each empty until then."""

    messages: Annotated[list[AnyMessage], add_messages]
    model_calls: int
    cost: float
    confirming: dict[str, Any]
    criteria: str
    remembered: str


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
    if state["remembered"]:
        system += f"\n\nWhat you remember about them:\n{state['remembered']}"
    reply = llm.invoke([SystemMessage(system), *state["messages"]])
    return {
        "messages": [reply],
        "model_calls": state["model_calls"] + 1,
        "cost": state["cost"] + harness.model_call(reply)["cost"],
    }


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


def called(call: ToolCall) -> dict[str, Any]:
    """A tool call's card as it starts: the tool, its kind, main input and args."""
    return {
        "call_id": call["id"],
        "tool": call["name"],
        "kind": KINDS.get(call["name"], "claims"),
        "input": main_input(call["args"]),
        "args": call["args"],
    }


def outcome_card(call: ToolCall, message: ToolMessage, began: float) -> dict[str, Any]:
    """A tool call's card once it has run: done or refused, its result trimmed,
    its sources and the seconds since it began."""
    return {
        "call_id": call["id"],
        "status": "refused" if message.status == "error" else "done",
        "content": message.text[:SHOWN],
        "sources": sources_of(message),
        "seconds": round(time.monotonic() - began, 3),
    }


def carded(
    request: ToolCallRequest,
    execute: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
) -> ToolMessage | Command[Any]:
    """Run one tool call with its card: the call recorded as it starts, then its
    result, done or refused, trimmed, with its sources and the tool's own seconds."""
    context = cast(CopilotContext, request.runtime.context)
    call = request.tool_call
    record(context, "tool_call", called(call))
    began = time.monotonic()
    outcome = refused(request, execute)
    record(context, "tool_result", outcome_card(call, result_of(outcome), began))
    return outcome


CANCELED = "Canceled. Nothing was signed off or paid."

CHANGED = (
    "The claim changed since the card was shown, so I canceled this sign-off "
    "without making a payment. Please ask again."
)

ONE_A_TURN = "One sign-off a turn. Please ask me again for the next one."


def asked(state: CopilotState) -> ToolCall:
    """The one tool call the last reply asked for."""
    return cast(AIMessage, state["messages"][-1]).tool_calls[0]


def after_agent(state: CopilotState) -> str:
    """Run the tools the model asked for, check a sign-off asked alone, or end the
    turn, through its memory, when it asked for none."""
    last = state["messages"][-1]
    calls = last.tool_calls if isinstance(last, AIMessage) else []
    if not calls:
        return "remember"
    alone = len(calls) == 1 and calls[0]["name"] == SIGN_OFF
    return "check_sign_off" if alone else "tools"


def after_tools(state: CopilotState) -> str:
    """Report the success criteria once a tool has worked them out, else go back to
    the model."""
    return "report_criteria" if state["criteria"] else "agent"


def report_criteria(state: CopilotState) -> dict[str, Any]:
    """End the turn with the success criteria's table and its line as the answer,
    with no model call."""
    return {"messages": [AIMessage(state["criteria"])]}


def why_not(state: CopilotState, context: CopilotContext, call: ToolCall) -> str:
    """Why the handler can't sign this claim off now, or an empty string."""
    claim_id = call["args"].get("claim_id")
    if not isinstance(claim_id, str):
        return "Name the claim to sign off by its id, such as CLM-1008"
    if state["confirming"]:
        return ONE_A_TURN
    handler = context.handler
    if not handler["can_approve_over_limit"]:
        return f"{handler['name']} can't sign off payouts over the limit"
    claim = copilot_api.get_claim(context.sign_in, claim_id)
    if claim["copy_of"]:
        return f"Claim {claim_id} is a copy for an evaluation, which nobody signs off"
    if claim["status"] != "waiting_for_sign_off":
        return f"Claim {claim_id} is {claim['status']}, not waiting_for_sign_off"
    return ""


def check_sign_off(
    state: CopilotState, runtime: Runtime[CopilotContext]
) -> Command[Any]:
    """Check a sign-off asked for alone, in code: on to the handler's confirmation,
    or back to the model with a refused card and why."""
    context = runtime.context
    call = asked(state)
    began = time.monotonic()
    try:
        reason = why_not(state, context, call)
    except httpx.HTTPStatusError as by_app:
        reason = api.refusal(by_app)
    if not reason:
        confirming = {"claim_id": call["args"]["claim_id"], "call_id": call["id"]}
        return Command(goto="confirm", update={"confirming": confirming})
    refused = ToolMessage(
        reason, tool_call_id=call["id"], name=SIGN_OFF, status="error"
    )
    record(context, "tool_call", called(call))
    record(context, "tool_result", outcome_card(call, refused, began))
    return Command(goto="agent", update={"messages": [refused]})


def confirm(state: CopilotState) -> Command[Any]:
    """Pause for the handler's answer on the card, naming only the claim."""
    answer = interrupt({"claim_id": state["confirming"]["claim_id"]})
    goto = "sign_off" if answer["answer"] == "sign_off" else "cancelled"
    return Command(goto=goto, update={"confirming": state["confirming"] | answer})


def signed_off_by(context: CopilotContext, claim_id: str) -> dict[str, Any] | None:
    """The claim, when this handler has already signed it off, as after a restart."""
    claim = copilot_api.get_claim(context.sign_in, claim_id)
    decision = claim["decision"] or {}
    mine = decision.get("signed_off_by") == context.handler["name"]
    return claim if mine else None


def sign_off(state: CopilotState, runtime: Runtime[CopilotContext]) -> dict[str, Any]:
    """Sign the claim off through the app with the handler's sign-in, which pays it,
    with its card; the app's answer, paid or refused, is the tool's result."""
    context = runtime.context
    confirming = state["confirming"]
    call = asked(state)
    record(context, "tool_call", called(call))
    began = time.monotonic()
    claim_id = confirming["claim_id"]
    try:
        content = text(copilot_api.sign_off_claim(context.sign_in, claim_id))
        status = "success"
    except httpx.HTTPStatusError as by_app:
        already = signed_off_by(context, claim_id)
        content = text(already) if already else api.refusal(by_app)
        status = "success" if already else "error"
    message = ToolMessage(
        content, tool_call_id=call["id"], name=SIGN_OFF, status=status
    )
    record(context, "tool_result", outcome_card(call, message, began))
    return {"messages": [message]}


def cancelled(state: CopilotState) -> dict[str, Any]:
    """Answer the sign-off's call as canceled, and end the turn with a reply written
    in code, with no model call."""
    confirming = state["confirming"]
    call = asked(state)
    if confirming["changed"]:
        reply = CHANGED
    else:
        reply = (
            f"I haven't signed off {confirming['claim_id']}. "
            "What would you like to do instead?"
        )
    answered = ToolMessage(CANCELED, tool_call_id=call["id"], name=SIGN_OFF)
    return {"messages": [answered, AIMessage(reply)]}


MEMORIES = 5
"""The most notes one lookup of the handler's memory gives."""

RECALL = "search_memory"
"""The memory lookup's name on its card."""


def memory_store() -> BaseStore | None:
    """The Copilot's memory of each handler: AgentCore Memory at
    UNDERCOVER_COPILOT_MEMORY_ID, in the AWS CLI's region, or none when it isn't
    set."""
    memory_id = os.getenv("UNDERCOVER_COPILOT_MEMORY_ID")
    if not memory_id:
        return None
    region = boto3.Session().region_name
    return harness.AgentCoreMemoryStore(memory_id=memory_id, region_name=region)


def message_of(state: CopilotState) -> str:
    """The turn's message: the thread's last message from the handler."""
    return next(
        m.text for m in reversed(state["messages"]) if isinstance(m, HumanMessage)
    )


def recall(state: CopilotState, runtime: Runtime[CopilotContext]) -> dict[str, Any]:
    """Look the handler's notes up with the turn's message, as a memory card, and
    keep them for this turn's system prompt. Without memory, nothing; when
    AgentCore can't be reached, a refused card, a warning, and no notes."""
    store = runtime.store
    if store is None:
        return {"remembered": ""}
    context = runtime.context
    message = message_of(state)
    namespace = ("handlers", context.handler["handler_id"])
    args = {"namespace": list(namespace), "query": message, "limit": MEMORIES}
    call = ToolCall(name=RECALL, args=args, id=f"recall-{context.turn_id}")
    record(context, "tool_call", called(call) | {"kind": "memory", "input": message})
    began = time.monotonic()
    try:
        found = store.search(namespace, query=message, limit=MEMORIES)
    except (BotoCoreError, ClientError) as error:
        logger.warning("Turn %s couldn't search memory: %s", context.turn_id, error)
        refused = ToolMessage(
            f"Memory couldn't be searched: {error}",
            tool_call_id=call["id"],
            status="error",
        )
        record(context, "tool_result", outcome_card(call, refused, began))
        return {"remembered": ""}
    notes = [item.value["content"] for item in found]
    result = ToolMessage(text(notes), tool_call_id=call["id"])
    record(context, "tool_result", outcome_card(call, result, began))
    return {"remembered": "\n".join(f"- {note}" for note in notes)}


def remember(state: CopilotState, runtime: Runtime[CopilotContext]) -> dict[str, Any]:
    """Save the turn's message and its answer to the handler's memory, as two
    events holding their text only, with the handler as the actor and the
    conversation as the session. Without memory, nothing; when AgentCore can't be
    reached, a warning, and the turn is still done."""
    store = runtime.store
    if store is None:
        return {}
    context = runtime.context
    session = (context.handler["handler_id"], context.conversation_id)
    answer = state["messages"][-1].text
    try:
        store.put(session, "message", {"message": HumanMessage(message_of(state))})
        store.put(session, "answer", {"message": AIMessage(answer)})
    except (BotoCoreError, ClientError) as error:
        logger.warning("Turn %s wasn't saved to memory: %s", context.turn_id, error)
    return {}


@cache
def copilot_graph() -> harness.Agent:
    """Build the Copilot's graph once per process, with no saver of its own."""
    builder = StateGraph(CopilotState, context_schema=CopilotContext)
    builder.add_node("agent", agent, retry_policy=harness.MODEL_RETRY)
    tools = ToolNode(COPILOT_TOOLS, handle_tool_errors=False, wrap_tool_call=carded)
    builder.add_node("tools", tools)
    builder.add_node("report_criteria", report_criteria)
    builder.add_node(
        "check_sign_off", check_sign_off, destinations=("confirm", "agent")
    )
    builder.add_node("confirm", confirm, destinations=("sign_off", "cancelled"))
    builder.add_node("sign_off", sign_off)
    builder.add_node("cancelled", cancelled)
    builder.add_node("recall", recall)
    builder.add_node("remember", remember)
    builder.add_edge(START, "recall")
    builder.add_edge("recall", "agent")
    builder.add_conditional_edges(
        "agent", after_agent, ["tools", "check_sign_off", "remember"]
    )
    builder.add_conditional_edges("tools", after_tools, ["report_criteria", "agent"])
    builder.add_edge("report_criteria", "remember")
    builder.add_edge("sign_off", "agent")
    builder.add_edge("cancelled", "remember")
    builder.add_edge("remember", END)
    return builder.compile()


def copilot_graph_with_saver(store: BaseStore | None = None) -> harness.Agent:
    """The Copilot's graph with the process's saver, and its memory if any."""
    update = {"checkpointer": harness.checkpointer(), "store": store}
    return copilot_graph().copy(update=update)
