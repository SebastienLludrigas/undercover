"""The UnderCover Agent's harness: the model, the middleware, and the claim agent
and queue agent built and run on them."""

import contextvars
import os
from collections.abc import Callable, Iterator
from typing import Any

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
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command
from pydantic import SecretStr

from agent import api
from agent.tools import CLAIM_TOOLS, QUEUE_TOOLS, RunContext

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
MODEL_TIMEOUT = 120
MODEL_RETRIES = 3
RETRY_DELAY = 1.0
CLAIM_STEPS = 60
STEPS_PER_CLAIM = 20

Agent = CompiledStateGraph[Any, Any, Any, Any]


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or DeepSeek V4.1 Flash by default.

    The client doesn't retry on its own: retries happen in the agent's middleware.
    """
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
        timeout=MODEL_TIMEOUT,
        max_retries=0,
    )


def retry() -> ModelRetryMiddleware[Any, Any]:
    """Retry a failed model call with backoff; when the retries run out, the
    error becomes the model's reply. Either agent can use it."""
    return ModelRetryMiddleware(
        max_retries=MODEL_RETRIES, initial_delay=RETRY_DELAY, on_failure="continue"
    )


class RefusalsAsResults(AgentMiddleware[AgentState[Any], Any]):
    """Give the backend's refusal of a tool's request back to the model as the
    tool's result, so it can read why and carry on. Either agent can use it."""

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        try:
            return handler(request)
        except httpx.HTTPStatusError as refusal:
            return ToolMessage(
                refusal.response.text,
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


def stream(
    agent: Agent,
    task: str,
    config: RunnableConfig,
    context: RunContext | None = None,
) -> Iterator[AnyMessage]:
    """Run an agent on a task, yielding each new message as it comes."""
    for update in agent.stream(
        {"messages": [HumanMessage(task)]},
        config=config,
        context=context,
        stream_mode="updates",
    ):
        for node in update.values():
            yield from (node or {}).get("messages", [])


def run_claim_agent(
    llm: BaseChatModel, claim_id: str, thread_id: str
) -> Iterator[AnyMessage]:
    """Run a new claim agent on one claim, on its own thread."""
    agent = create_agent(
        llm,
        tools=CLAIM_TOOLS,
        system_prompt=api.get_instructions()["claim"],
        middleware=[retry(), RefusalsAsResults()],
        checkpointer=InMemorySaver(),
    )
    config: RunnableConfig = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": CLAIM_STEPS,
        "callbacks": tracing(),
        "metadata": {"langfuse_session_id": session(claim_id, thread_id)},
    }
    return stream(agent, f"Decide claim {claim_id}.", config)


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
    return stream(agent, task, config, context)
