"""The UnderCover Agent's harness: the models, the claim graph with the security
check before the claim agent's model and its pause for a handler's sign-off, where
it saves its progress, its memory of each customer, and running the claim agent and
the improver."""

import contextvars
import json
import logging
import os
import threading
from collections.abc import Callable, Iterator
from functools import cache
from typing import Annotated, Any, TypedDict, cast

import boto3
import httpx
from botocore.exceptions import BotoCoreError, ClientError
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentState,
    HumanInTheLoopMiddleware,
    InputAgentState,
    InterruptOnConfig,
    ModelCallLimitMiddleware,
    ModelRequest,
    ModelResponse,
    ToolCallRequest,
    after_model,
    before_model,
    wrap_model_call,
)
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.prebuilt.tool_node import ToolInvocationError
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import Command, RetryPolicy, StateSnapshot, interrupt
from langgraph_checkpoint_aws import AgentCoreMemoryStore
from mcp.shared.exceptions import McpError
from openai import OpenAIError
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, SecretStr, ValidationError

from agent import api, handler_answer, improver_api, screening
from agent.direct import Direct
from agent.gateway import Gateway
from agent.tools import (
    CLAIM_TOOLS,
    IMPROVER_TOOLS,
    ClaimContext,
    ImproverContext,
    Route,
    claim_as_read,
    is_allowed,
    search_memory,
    text,
)

logger = logging.getLogger("uvicorn.error")

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
MODEL_TIMEOUT = 120
MODEL_RETRIES = 3
RETRY_DELAY = 1.0
MAX_MODEL_CALLS = 30
IMPROVER = {"model": "openai/gpt-6-luna", "reasoning_effort": "medium"}
"""The improver's model and reasoning effort."""
CHECK = {"model": "openai/gpt-6-luna", "reasoning_effort": "none"}
"""The security check's model and reasoning effort, outside every version."""
CHECK_ATTEMPTS = 3
MAX_IMPROVER_CALLS = 30
SCHEMA = "undercover"
CONNECTIONS = 4
CONNECTION_WAIT = 120
CONTEXT_URL = "http://127.0.0.1:8006/mcp"
"""The context layer on the laptop, when UNDERCOVER_CONTEXT isn't set."""
REMEMBERED_CLAIM = (
    "summary",
    "claim_type",
    "incident_date",
    "incident_location",
    "items",
)
"""What memory keeps of a claim: never the story, where a customer's text could try
to instruct us, nor the documents, which hold whole medical records."""
REMEMBERED_DECISION = ("decision", "payout", "section", "reason")
"""What memory keeps of the claim agent's decision."""

MODEL_RETRY = RetryPolicy(
    initial_interval=RETRY_DELAY, max_attempts=MODEL_RETRIES + 1, retry_on=OpenAIError
)

TRANSIENT = (ModelRateLimitError, ModelTimeoutError)


class UnreadableScreening(Exception):
    """The security check's answer couldn't be read."""


CHECK_RETRY = RetryPolicy(
    initial_interval=0,
    jitter=False,
    max_attempts=CHECK_ATTEMPTS,
    retry_on=UnreadableScreening,
)
"""Ask the check again at once when its answer can't be read, and never on any
other error."""

Agent = CompiledStateGraph[Any, Any, Any, Any]


def model_settings(version: dict[str, Any]) -> tuple[str, str]:
    """Return the model's name and reasoning effort: the version's, or the model in
    MODEL_NAME at `default`, which sets none."""
    name = os.getenv("MODEL_NAME")
    if name:
        return name, "default"
    return version["model"], version["reasoning_effort"]


def model(version: dict[str, Any]) -> ChatOpenAI:
    """Return the model for a version of the configuration, from model_settings().

    The client doesn't retry on its own: the claim graph's `agent` node retries.
    """
    name, effort = model_settings(version)
    return ChatOpenAI(
        model=name,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if effort == "default" else effort,
        timeout=MODEL_TIMEOUT,
        max_retries=0,
    )


class TooManyModelCalls(Exception):
    """The claim agent reached its limit of model calls without a decision."""


class ClaimState(TypedDict):
    """What the claim graph keeps for one claim on its thread. `screening` is the
    security check's result, empty until it has run. `decision` and `status` are
    the backend's record of them, the decision empty until there is one."""

    messages: Annotated[list[AnyMessage], add_messages]
    model_calls: int
    screening: dict[str, Any]
    decision: dict[str, Any]
    status: str


def claim_route() -> Route:
    """The route to the claim agent's tools, read as a claim run is built: the
    Gateway at UNDERCOVER_GATEWAY_URL when it is set, or else the direct route,
    with the context layer at UNDERCOVER_CONTEXT or on the laptop."""
    gateway = os.getenv("UNDERCOVER_GATEWAY_URL")
    if gateway:
        return Gateway(gateway)
    return Direct(os.getenv("UNDERCOVER_CONTEXT") or CONTEXT_URL)


def memory_store(claim: dict[str, Any]) -> BaseStore | None:
    """The memory of each customer for a claim run, read as the run is built:
    AgentCore Memory at UNDERCOVER_MEMORY_ID, in the AWS CLI's region, or none when
    it isn't set or the claim is an evaluation's copy, so evaluations and their
    scores don't depend on memory."""
    memory_id = os.getenv("UNDERCOVER_MEMORY_ID")
    if not memory_id or claim["copy_of"]:
        return None
    region = boto3.Session().region_name
    return AgentCoreMemoryStore(memory_id=memory_id, region_name=region)


def model_call(reply: BaseMessage) -> dict[str, Any]:
    """A reply's model, tokens and cost, as OpenRouter reports them."""
    usage = reply.response_metadata["token_usage"]
    return {
        "model": reply.response_metadata["model_name"],
        "prompt_tokens": usage["prompt_tokens"],
        "completion_tokens": usage["completion_tokens"],
        "cost": usage["cost"],
    }


def record_model_call(claim_id: str, run_id: str | None, reply: BaseMessage) -> None:
    """Record a reply's model, tokens and cost with the run."""
    api.record_model_call(claim_id, {"run_id": run_id, **model_call(reply)})


def check_model() -> ChatOpenAI:
    """The security check's model: GPT-6 Luna at none, or MODEL_NAME at default."""
    return model(CHECK)


def screen(state: ClaimState, runtime: Runtime[ClaimContext]) -> dict[str, Any]:
    """Check the claim, as the claim agent reads it, for instructions hidden in
    what the customer wrote, before the claim agent's model sees it. Record the
    call, then the result as a step: in the graph's state, a message would reach
    the claim agent's model."""
    claim_id = runtime.context.claim_id
    claim = claim_as_read(api.get_claim(claim_id))
    reply, found = screening.screen(check_model(), text(claim))
    record_model_call(claim_id, runtime.context.run_id, reply)
    if found is None:
        raise UnreadableScreening("the security check's answer couldn't be read")
    api.record_step(claim_id, {"kind": "screening", "content": screening.line(found)})
    return {"screening": found.model_dump()}


def refer(state: ClaimState, runtime: Runtime[ClaimContext]) -> dict[str, Any]:
    """Refer a claim the check flagged to a handler, with the check's reason, and
    keep the backend's decision and the claim's status."""
    body = {
        "decision": "refer",
        "payout": 0,
        "section": screening.SECTION,
        "reason": state["screening"]["reason"],
        "decided_by": screening.DECIDED_BY,
    }
    claim = api.record_decision(runtime.context.claim_id, body)
    return {"decision": claim["decision"], "status": claim["status"]}


def agent(state: ClaimState, runtime: Runtime[ClaimContext]) -> dict[str, Any]:
    """Call the model with the claim tools, and `search_memory` when the run has
    memory, within the limit of model calls, and record the call."""
    if state["model_calls"] >= MAX_MODEL_CALLS:
        raise TooManyModelCalls(
            f"the claim agent made {MAX_MODEL_CALLS} model calls without a decision"
        )
    tools = [*CLAIM_TOOLS, search_memory] if runtime.store else CLAIM_TOOLS
    llm = runtime.context.model.bind_tools(tools)
    prompt = [SystemMessage(runtime.context.instructions), *state["messages"]]
    reply = llm.invoke(prompt)
    record_model_call(runtime.context.claim_id, runtime.context.run_id, reply)
    return {"messages": [reply], "model_calls": state["model_calls"] + 1}


def refusal(
    error: httpx.HTTPStatusError | ToolException | ToolInvocationError,
) -> str:
    """The refusal of the app or the context layer, on either route, or what was
    wrong with the tool's arguments, in words for the model."""
    if isinstance(error, ToolInvocationError):
        return error.message
    if isinstance(error, ToolException):
        return str(error)
    return error.response.text


REFUSED_BY_GATEWAY = {"refused_by": "gateway"}
"""The artifact of a tool's result the Gateway refused."""


def refused_call(
    request: ToolCallRequest,
    execute: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
) -> ToolMessage | Command[Any]:
    """Give a refused tool call back to the model as the tool's result, so the
    claim's work goes on: the Gateway's refusal marked as its, and the app's or the
    context layer's, or invalid arguments, as `refusal` words them. Any other error
    fails the claim with its own cause."""
    try:
        return execute(request)
    except McpError as by_gateway:
        reason = f"The Gateway refused the call: {by_gateway}"
        artifact = REFUSED_BY_GATEWAY
    except (httpx.HTTPStatusError, ToolException, ToolInvocationError) as refused:
        reason, artifact = refusal(refused), None
    call = request.tool_call
    return ToolMessage(
        reason,
        tool_call_id=call["id"],
        name=call["name"],
        status="error",
        artifact=artifact,
    )


def refusal_step(tool: str, reason: str, gateway: bool) -> api.Step:
    """A refused tool call as a step: the tool, by the name it shows by on its
    route, the reason, and whether the Gateway refused it."""
    content = {"tool": tool, "reason": reason, "gateway": gateway}
    return {"kind": "refusal", "content": json.dumps(content)}


def remember(state: ClaimState, runtime: Runtime[ClaimContext]) -> dict[str, Any]:
    """Save the claim and the claim agent's decision to memory, as the customer's
    message and the agent's, with the customer as the actor and the claim as the
    session, and record what was saved as a step. A run without memory, as when work
    carries on after memory was turned off, saves nothing. When AgentCore can't be
    reached, log a warning: the claim keeps its decision."""
    store = runtime.store
    if store is None:
        return {}
    context = runtime.context
    claim = api.get_claim(context.claim_id)
    saved = {
        "claim": {field: claim[field] for field in REMEMBERED_CLAIM},
        "decision": {field: state["decision"][field] for field in REMEMBERED_DECISION},
    }
    session = (context.customer_id, context.claim_id)
    try:
        store.put(session, "claim", {"message": HumanMessage(text(saved["claim"]))})
        decision = AIMessage(text(saved["decision"]))
        store.put(session, "decision", {"message": decision})
    except (BotoCoreError, ClientError) as error:
        logger.warning("%s wasn't saved to memory: %s", context.claim_id, error)
        return {}
    step: api.Step = {"kind": "memory_save", "content": json.dumps(saved)}
    api.record_step(context.claim_id, step)
    return {}


def pay(state: ClaimState, runtime: Runtime[ClaimContext]) -> dict[str, Any]:
    """Pay the approved payout through the route, and keep the claim's status from
    the backend. A payment the Gateway refuses is recorded as its refusal, and the
    claim is held for a handler's sign-off, which pays it."""
    context = runtime.context
    try:
        claim = context.route.pay_claim(context.claim_id, state["decision"]["payout"])
    except McpError as refused:
        tool = context.route.name("pay_claim")
        api.record_step(context.claim_id, refusal_step(tool, str(refused), True))
        claim = api.hold_for_sign_off(context.claim_id)
    return {"status": claim["status"]}


def after_screen(state: ClaimState) -> str:
    """Refer a claim the check flagged, and give any other to the claim agent."""
    return "refer" if state["screening"]["instructions_found"] else "agent"


def after_agent(state: ClaimState) -> str:
    """Run the tools the model asked for, or stop when it asked for none."""
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else END


def end_of_work(runtime: Runtime[ClaimContext]) -> str:
    """The end of the work on a claim: remember it when the run has memory."""
    return "remember" if runtime.store else END


def held(runtime: Runtime[ClaimContext]) -> str:
    """Wait for a handler's sign-off on an approval the app holds for one, except on
    an evaluation's copy, which nobody signs off."""
    return end_of_work(runtime) if runtime.context.copy else "wait_for_sign_off"


def after_tools(state: ClaimState, runtime: Runtime[ClaimContext]) -> str:
    """Go back to the model until there is a decision. Then wait for a sign-off on a
    payout the app holds, pay any other approval, or end the work."""
    if not state["decision"]:
        return "agent"
    if state["status"] == "waiting_for_sign_off":
        return held(runtime)
    if state["decision"]["decision"] == "approve":
        return "pay"
    return end_of_work(runtime)


def after_pay(state: ClaimState, runtime: Runtime[ClaimContext]) -> str:
    """Wait for a sign-off on a payment the Gateway refused, or end the work."""
    if state["status"] == "waiting_for_sign_off":
        return held(runtime)
    return end_of_work(runtime)


def wait_for_sign_off(
    state: ClaimState, runtime: Runtime[ClaimContext]
) -> dict[str, Any]:
    """Pause until a handler answers the approval the app holds for a sign-off,
    with the claim's place saved on its thread. A resume runs this node again from
    the top, so the pause comes first. A sign-off has paid the claim, which is
    decided. A send back forgets the decision, so nothing can pay it, gives the
    model the handler's note and its full allowance of model calls again."""
    answer = interrupt(
        {"claim_id": runtime.context.claim_id, "payout": state["decision"]["payout"]}
    )
    if answer["answer"] == "signed_off":
        return {"status": "decided"}
    return {
        "decision": {},
        "status": "in_progress",
        "model_calls": 0,
        "messages": [HumanMessage(handler_answer.sent_back_message(answer))],
    }


def after_answer(state: ClaimState, runtime: Runtime[ClaimContext]) -> str:
    """End the work once a handler has signed the approval off, or decide again
    once they have sent it back."""
    return end_of_work(runtime) if state["decision"] else "agent"


POOL_OPENING = threading.Lock()
"""Lets one claim run at a time ask for the pool, so claim runs that start at once
wait for the first to open it rather than each open one of their own."""


def pool() -> ConnectionPool[Connection[DictRow]]:
    """The process's pool of connections to Postgres, opened once."""
    with POOL_OPENING:
        return open_pool()


@cache
def open_pool() -> ConnectionPool[Connection[DictRow]]:
    """Open the process's pool of connections to Postgres at DATABASE_URL, in the
    undercover schema, with no prepared statements so either of Supabase's poolers
    works, and set up the savers' tables once. Its claim runs share its 4
    connections and wait for one rather than fail."""
    connections = ConnectionPool[Connection[DictRow]](
        os.environ["DATABASE_URL"],
        min_size=1,
        max_size=CONNECTIONS,
        timeout=CONNECTION_WAIT,
        open=True,
        kwargs={
            "autocommit": True,
            "prepare_threshold": None,
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
    )
    PostgresSaver(connections).setup()
    return connections


@cache
def memory() -> InMemorySaver:
    """The process's one saver in memory, for when there is no DATABASE_URL."""
    return InMemorySaver()


def checkpointer() -> BaseCheckpointSaver[Any]:
    """Return where one claim run saves its progress: a PostgresSaver of its own on
    the process's pool with DATABASE_URL, since each saver holds a lock around its
    reads and writes, and the process's saver in memory without it."""
    if not os.getenv("DATABASE_URL"):
        return memory()
    return PostgresSaver(pool())


@cache
def claim_graph() -> Agent:
    """Build the claim graph once per process, with no saver of its own."""
    builder = StateGraph(ClaimState, context_schema=ClaimContext)
    builder.add_node("screen", screen, retry_policy=CHECK_RETRY)
    builder.add_node("refer", refer)
    builder.add_node("agent", agent, retry_policy=MODEL_RETRY)
    tools = ToolNode(
        [*CLAIM_TOOLS, search_memory],
        handle_tool_errors=False,
        wrap_tool_call=refused_call,
    )
    builder.add_node("tools", tools)
    builder.add_node("wait_for_sign_off", wait_for_sign_off)
    builder.add_node("remember", remember)
    builder.add_node("pay", pay)
    builder.add_edge(START, "screen")
    builder.add_conditional_edges("screen", after_screen, ["refer", "agent"])
    builder.add_edge("refer", END)
    builder.add_conditional_edges("agent", after_agent, ["tools", END])
    builder.add_conditional_edges(
        "tools", after_tools, ["agent", "wait_for_sign_off", "pay", "remember", END]
    )
    builder.add_conditional_edges(
        "pay", after_pay, ["wait_for_sign_off", "remember", END]
    )
    builder.add_conditional_edges(
        "wait_for_sign_off", after_answer, ["agent", "remember", END]
    )
    builder.add_edge("remember", END)
    return builder.compile()


def claim_graph_with_saver(store: BaseStore | None = None) -> Agent:
    """The claim graph with a saver for one claim run, and its memory if any."""
    return claim_graph().copy(update={"checkpointer": checkpointer(), "store": store})


def tracing() -> list[BaseCallbackHandler]:
    """Return Langfuse's handler when its keys are in the environment."""
    return [CallbackHandler()] if os.getenv("LANGFUSE_PUBLIC_KEY") else []


def session(claim_id: str, thread_id: str) -> str:
    """Name the Langfuse session for a claim's work on one thread."""
    return f"{claim_id}-{thread_id}"


def in_own_trace[T](work: Callable[[], T]) -> T:
    """Do work in a fresh context, so a claim agent run inside the dispatcher's
    worker is a root run, which is where Langfuse sets the session and tags."""
    return contextvars.Context().run(work)


def messages(updates: Iterator[dict[str, Any]]) -> Iterator[AnyMessage]:
    """Yield each new message from a graph's stream of updates. A node writes a
    dict, or a list of them when a tool returns a Command; a pause writes no
    message."""
    for update in updates:
        for node, written in update.items():
            if node == "__interrupt__":
                continue
            for write in written if isinstance(written, list) else [written]:
                yield from (write or {}).get("messages", [])


def run_claim_graph(
    context: ClaimContext,
    thread_id: str,
    work: ClaimState | Command[Any] | None,
    store: BaseStore | None,
) -> Iterator[AnyMessage]:
    """Run the claim graph on the claim's thread, with its memory if any, in the
    context's run if any, traced in the claim's session and tagged with the run and
    its round, and yield each new message as it comes. With no work, it goes on from
    the last saved step."""
    session_id = session(context.claim_id, thread_id)
    metadata: dict[str, Any] = {"langfuse_session_id": session_id}
    tags = [tag for tag in (context.run_id, context.round_id) if tag]
    if tags:
        metadata["langfuse_tags"] = tags
    config: RunnableConfig = {
        "configurable": {"thread_id": thread_id},
        "callbacks": tracing(),
        "metadata": metadata,
    }
    updates = claim_graph_with_saver(store).stream(
        work, config, context=context, stream_mode="updates", durability="sync"
    )
    return messages(updates)


def start(claim_id: str) -> ClaimState:
    """The claim graph's state before its first step on a claim."""
    return {
        "messages": [HumanMessage(f"Decide claim {claim_id}.")],
        "model_calls": 0,
        "screening": {},
        "decision": {},
        "status": "in_progress",
    }


def run_claim_agent(
    context: ClaimContext, thread_id: str, store: BaseStore | None
) -> Iterator[AnyMessage]:
    """Run the claim graph on a claim from the start, on the claim's thread."""
    return run_claim_graph(context, thread_id, start(context.claim_id), store)


def saved_state(claim: dict[str, Any]) -> StateSnapshot:
    """The claim graph's state as saved on the claim's thread."""
    config: RunnableConfig = {"configurable": {"thread_id": claim["thread_id"]}}
    return claim_graph_with_saver().get_state(config)


def paused(claim: dict[str, Any]) -> bool:
    """Whether the claim's thread has a pause waiting for a handler's answer."""
    return bool(saved_state(claim).interrupts)


def carry_on_claim_agent(
    context: ClaimContext, claim: dict[str, Any], store: BaseStore | None
) -> Iterator[AnyMessage]:
    """Carry the claim graph on where it stopped, on the claim's thread: with the
    handler's answer in the app's record when its next step is the pause, whether
    the pause has run or not; from the start when nothing was saved and there is no
    decision; otherwise from the last saved step."""
    saved = saved_state(claim)
    work: ClaimState | Command[Any] | None = None
    if saved.next == ("wait_for_sign_off",):
        work = Command(resume=handler_answer.answer_of(claim))
    elif saved.created_at is None and not claim["decision"]:
        work = start(claim["claim_id"])
    return run_claim_graph(context, claim["thread_id"], work, store)


def improver_model() -> ChatOpenAI:
    """The improver's model: GPT-6 Luna at medium, or MODEL_NAME at default."""
    return model(IMPROVER)


@before_model(can_jump_to=["end"])
def stop_with_round(
    state: AgentState[Any], runtime: Runtime[ImproverContext]
) -> dict[str, Any] | None:
    """End the improver's work once its round is stopped."""
    if improver_api.get_round(runtime.context.round_id)["status"] == "stopped":
        return {"jump_to": "end"}
    return None


@wrap_model_call
def one_tool_call(
    request: ModelRequest[ImproverContext],
    handler: Callable[[ModelRequest[ImproverContext]], ModelResponse[Any]],
) -> ModelResponse[Any]:
    """Ask the model for one tool call at a time, so a reply never holds two
    proposals."""
    settings = {**request.model_settings, "parallel_tool_calls": False}
    return handler(request.override(model_settings=settings))


@after_model
def record_improver_call(
    state: AgentState[Any], runtime: Runtime[ImproverContext]
) -> None:
    """Record each of the improver's model calls with its round."""
    reply = state["messages"][-1]
    improver_api.record_improver_call(runtime.context.round_id, model_call(reply))


def well_formed(call: ToolCall) -> bool:
    """Whether a tool call's arguments are the ones its tool takes."""
    tool = next(tool for tool in IMPROVER_TOOLS if tool.name == call["name"])
    try:
        cast(type[BaseModel], tool.tool_call_schema).model_validate(call["args"])
    except ValidationError:
        return False
    return True


def approval(models_allowed: dict[str, Any]) -> InterruptOnConfig:
    """A handler approves or rejects each proposal that reaches them: a proposal
    reaches them only with the arguments its tool takes and, for a change, a
    model and effort allowed, so the tool refuses the rest back to the
    improver."""

    def reaches_handler(request: ToolCallRequest) -> bool:
        call = request.tool_call
        if not well_formed(call):
            return False
        if call["name"] != "propose_change":
            return True
        args = call["args"]
        return is_allowed(models_allowed, args["model"], args["reasoning_effort"])

    return InterruptOnConfig(
        allowed_decisions=["approve", "reject"], when=reaches_handler
    )


def run_improver(
    instructions: str,
    context: ImproverContext,
    found: dict[str, Any],
    work: InputAgentState | Command[Any],
) -> dict[str, Any]:
    """Run the improver on its round's thread until it pauses on a proposal or
    finishes, traced in a session named after the round, and return its state."""
    middleware = [
        stop_with_round,
        ModelCallLimitMiddleware(thread_limit=MAX_IMPROVER_CALLS),
        HumanInTheLoopMiddleware(
            interrupt_on={
                "propose_change": approval(context.models_allowed),
                "propose_recipe": approval(context.models_allowed),
            }
        ),
        one_tool_call,
        record_improver_call,
    ]
    improver = create_agent(
        model=improver_model(),
        tools=IMPROVER_TOOLS,
        system_prompt=instructions,
        middleware=middleware,
        context_schema=ImproverContext,
        checkpointer=checkpointer(),
    )
    config: RunnableConfig = {
        "configurable": {"thread_id": found["thread_id"]},
        "callbacks": tracing(),
        "metadata": {"langfuse_session_id": f"Round {found['round_no']}"},
    }
    return improver.invoke(work, config, context=context, durability="sync")
