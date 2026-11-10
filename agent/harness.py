"""The UnderCover Agent's harness: the model, the claim graph and where it saves its
progress, the queue agent's middleware, and running both agents."""

import contextvars
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cache
from typing import Annotated, Any, TypedDict

import httpx
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ModelRetryMiddleware,
    ToolCallRequest,
    after_model,
)
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime
from langgraph.types import Command, RetryPolicy, interrupt
from openai import OpenAIError
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from agent import api
from agent.tools import CLAIM_TOOLS, QUEUE_TOOLS, RunContext

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openai/gpt-6-luna"
MODEL_TIMEOUT = 120
MODEL_RETRIES = 3
RETRY_DELAY = 1.0
MAX_MODEL_CALLS = 30
STEPS_PER_CLAIM = 20
SCHEMA = "undercover"

MODEL_RETRY = RetryPolicy(
    initial_interval=RETRY_DELAY, max_attempts=MODEL_RETRIES + 1, retry_on=OpenAIError
)

Agent = CompiledStateGraph[Any, Any, Any, Any]


def model_settings() -> tuple[str, str]:
    """Return the model's name and reasoning effort: GPT-6 Luna at low by default,
    or the model in MODEL_NAME with none."""
    name = os.getenv("MODEL_NAME")
    return (name, "none") if name else (DEFAULT_MODEL, "low")


def model() -> ChatOpenAI:
    """Return the model from model_settings().

    The client doesn't retry on its own: the claim graph and the queue agent's
    middleware retry.
    """
    name, effort = model_settings()
    return ChatOpenAI(
        model=name,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if effort == "none" else effort,
        timeout=MODEL_TIMEOUT,
        max_retries=0,
    )


class TooManyModelCalls(Exception):
    """The claim agent reached its limit of model calls without a decision."""


class ClaimState(TypedDict):
    """What the claim graph keeps for one claim on its thread. `decision` and
    `status` are the backend's record of them, the decision empty until there is
    one, and `signed_off_by` is empty until a handler signs off."""

    messages: Annotated[list[AnyMessage], add_messages]
    claim_id: str
    model_calls: int
    decision: dict[str, Any]
    status: str
    signed_off_by: str


@dataclass
class ClaimContext:
    """What the claim graph's nodes work with: the model, the claim instructions,
    and the run the work happens in, if any."""

    model: BaseChatModel
    instructions: str
    run_id: str | None


def record_model_call(claim_id: str, run_id: str | None, reply: BaseMessage) -> None:
    """Record a reply's model, tokens and cost, as OpenRouter reports them, with
    the run."""
    usage = reply.response_metadata["token_usage"]
    call = {
        "run_id": run_id,
        "model": reply.response_metadata["model_name"],
        "prompt_tokens": usage["prompt_tokens"],
        "completion_tokens": usage["completion_tokens"],
        "cost": usage["cost"],
    }
    api.record_model_call(claim_id, call)


def agent(state: ClaimState, runtime: Runtime[ClaimContext]) -> dict[str, Any]:
    """Call the model with the claim tools, within the limit of model calls, and
    record the call."""
    if state["model_calls"] >= MAX_MODEL_CALLS:
        raise TooManyModelCalls(
            f"the claim agent made {MAX_MODEL_CALLS} model calls without a decision"
        )
    llm = runtime.context.model.bind_tools(CLAIM_TOOLS)
    prompt = [SystemMessage(runtime.context.instructions), *state["messages"]]
    reply = llm.invoke(prompt)
    record_model_call(state["claim_id"], runtime.context.run_id, reply)
    return {"messages": [reply], "model_calls": state["model_calls"] + 1}


def refusal(error: httpx.HTTPStatusError) -> str:
    """Give the backend's refusal back to the model as the tool's result."""
    return error.response.text


def wait_for_sign_off(state: ClaimState) -> dict[str, Any]:
    """Wait for a handler to sign off a payout over the limit, and keep who did."""
    payout = state["decision"]["payout"]
    sign_off = interrupt({"claim_id": state["claim_id"], "payout": payout})
    return {"signed_off_by": sign_off["signed_off_by"]}


def pay(state: ClaimState) -> dict[str, Any]:
    """Pay the approved payout, and keep the claim's status from the backend."""
    claim = api.pay_claim(state["claim_id"], state["decision"]["payout"])
    return {"status": claim["status"]}


def after_agent(state: ClaimState) -> str:
    """Run the tools the model asked for, or stop when it asked for none."""
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else END


def after_tools(state: ClaimState) -> str:
    """Go back to the model until there is a decision; then wait for a sign-off,
    pay an approval or stop."""
    if state["status"] == "waiting_for_sign_off":
        return "wait_for_sign_off"
    if not state["decision"]:
        return "agent"
    return "pay" if state["decision"]["decision"] == "approve" else END


@cache
def checkpointer() -> BaseCheckpointSaver[Any]:
    """Return where the claim graph saves its progress, set up once per process:
    Postgres in the undercover schema with DATABASE_URL, and memory without it."""
    url = os.getenv("DATABASE_URL")
    if not url:
        return InMemorySaver()
    pool = ConnectionPool[Connection[DictRow]](
        url,
        min_size=1,
        max_size=4,
        open=True,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
    )
    saver = PostgresSaver(pool)
    saver.setup()
    return saver


@cache
def claim_graph() -> Agent:
    """Build the claim graph once per process, on the shared checkpointer."""
    builder = StateGraph(ClaimState, context_schema=ClaimContext)
    builder.add_node("agent", agent, retry_policy=MODEL_RETRY)
    builder.add_node("tools", ToolNode(CLAIM_TOOLS, handle_tool_errors=refusal))
    builder.add_node("wait_for_sign_off", wait_for_sign_off)
    builder.add_node("pay", pay)
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", after_agent, ["tools", END])
    builder.add_conditional_edges(
        "tools", after_tools, ["agent", "wait_for_sign_off", "pay", END]
    )
    builder.add_edge("wait_for_sign_off", "pay")
    builder.add_edge("pay", END)
    return builder.compile(checkpointer=checkpointer())


def retry() -> ModelRetryMiddleware[Any, Any]:
    """Retry the queue agent's failed model call with backoff; when the retries run
    out, the error becomes the model's reply."""
    return ModelRetryMiddleware(
        max_retries=MODEL_RETRIES, initial_delay=RETRY_DELAY, on_failure="continue"
    )


class RefusalsAsResults(AgentMiddleware[AgentState[Any], Any]):
    """Give the backend's refusal of the queue agent's request back to the model as
    the tool's result, so it can read why and carry on."""

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        try:
            return handler(request)
        except httpx.HTTPStatusError as error:
            return ToolMessage(
                refusal(error),
                tool_call_id=request.tool_call["id"],
                name=request.tool_call["name"],
            )


@after_model(can_jump_to=["model"])
def check_missed_claims(
    state: AgentState, runtime: Runtime[RunContext]
) -> dict[str, Any] | None:
    """Send the queue agent back to work when it is about to finish while its run
    still has claims to work."""
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return None
    remaining = api.get_run(runtime.context.run_id)["remaining"]
    if not remaining:
        return None
    reminder = (
        f"Your run still has claims to work: {', '.join(remaining)}. "
        "Work them before you finish."
    )
    return {"messages": [HumanMessage(reminder)], "jump_to": "model"}


def tracing() -> list[BaseCallbackHandler]:
    """Return Langfuse's handler when its keys are in the environment."""
    return [CallbackHandler()] if os.getenv("LANGFUSE_PUBLIC_KEY") else []


def session(claim_id: str, thread_id: str) -> str:
    """Name the Langfuse session for a claim's work on one thread."""
    return f"{claim_id}-{thread_id}"


def in_own_trace[T](work: Callable[[], T]) -> T:
    """Do work in a fresh context, so a claim agent run inside the queue agent's
    tool is a root run, which is where Langfuse sets the session."""
    return contextvars.Context().run(work)


def messages(updates: Iterator[dict[str, Any]]) -> Iterator[AnyMessage]:
    """Yield each new message from a graph's stream of updates. A node writes a
    dict, or a list of them when a tool returns a Command, and an interrupt writes
    no messages."""
    for update in updates:
        for node, written in update.items():
            if node == "__interrupt__":
                continue
            for write in written if isinstance(written, list) else [written]:
                yield from (write or {}).get("messages", [])


def run_claim_graph(
    llm: BaseChatModel,
    claim_id: str,
    thread_id: str,
    run_id: str | None,
    work: ClaimState | Command[Any] | None,
) -> Iterator[AnyMessage]:
    """Run the claim graph on the claim's thread, in the run if any, traced in the
    claim's session, and yield each new message as it comes. With no work, it goes
    on from the last saved step."""
    config: RunnableConfig = {
        "configurable": {"thread_id": thread_id},
        "callbacks": tracing(),
        "metadata": {"langfuse_session_id": session(claim_id, thread_id)},
    }
    context = ClaimContext(llm, api.get_instructions()["claim"], run_id)
    updates = claim_graph().stream(
        work, config, context=context, stream_mode="updates", durability="sync"
    )
    return messages(updates)


def start(claim_id: str) -> ClaimState:
    """The claim graph's state before its first step on a claim."""
    return {
        "messages": [HumanMessage(f"Decide claim {claim_id}.")],
        "claim_id": claim_id,
        "model_calls": 0,
        "decision": {},
        "status": "in_progress",
        "signed_off_by": "",
    }


def run_claim_agent(
    llm: BaseChatModel, claim_id: str, thread_id: str, run_id: str | None
) -> Iterator[AnyMessage]:
    """Run the claim graph on a claim from the start, on the claim's thread."""
    return run_claim_graph(llm, claim_id, thread_id, run_id, start(claim_id))


def carry_on_claim_agent(
    llm: BaseChatModel, claim: dict[str, Any], run_id: str | None
) -> Iterator[AnyMessage]:
    """Carry the claim graph on where it stopped, on the claim's thread: past the
    sign-off, with the sign-off the backend recorded on the decision; from the
    start when nothing was saved and there is no decision; otherwise from the last
    saved step."""
    claim_id, thread_id = claim["claim_id"], claim["thread_id"]
    decision = claim["decision"]
    saved = claim_graph().get_state({"configurable": {"thread_id": thread_id}})
    work: ClaimState | Command[Any] | None = None
    if saved.interrupts:
        sign_off = {k: decision[k] for k in ("signed_off_by", "signed_off_at")}
        work = Command(resume=sign_off)
    elif saved.created_at is None and not decision:
        work = start(claim_id)
    return run_claim_graph(llm, claim_id, thread_id, run_id, work)


def run_queue_agent(
    llm: BaseChatModel, context: RunContext, cap: int
) -> Iterator[AnyMessage]:
    """Run the queue agent over its run, at most `cap` claims."""
    agent = create_agent(
        llm,
        tools=QUEUE_TOOLS,
        system_prompt=api.get_instructions()["queue"],
        middleware=[retry(), RefusalsAsResults(), check_missed_claims],
        context_schema=RunContext,
    )
    task = f"Work the waiting claims in the queue, at most {cap} claims."
    config: RunnableConfig = {"recursion_limit": STEPS_PER_CLAIM * (cap + 1)}
    updates = agent.stream(
        {"messages": [HumanMessage(task)]},
        config,
        context=context,
        stream_mode="updates",
    )
    return messages(updates)
