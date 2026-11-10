"""The dispatcher: a LangGraph graph with no model that works a run's claims with up
to N claim agents at once. It lists the claims, fans them out with one `Send` per
claim, waits out rate limits and timeouts, tries a failed claim once more and
finishes the run. Each claim keeps its own thread and saves its own progress, so
the dispatcher saves none: the next dispatch finishes what a stopped one left."""

import logging
import operator
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import RetryPolicy, Send

from agent import api
from agent.harness import TRANSIENT

logger = logging.getLogger("uvicorn.error")

RETRY = RetryPolicy(retry_on=TRANSIENT, initial_interval=10, max_attempts=3)


class Dispatch(TypedDict):
    """What the dispatcher keeps for one run: the claims to work, and each claim's
    line as it comes back."""

    claims: list[str]
    lines: Annotated[list[str], operator.add]


class ClaimToWork(TypedDict):
    """One claim the dispatcher sends to a claim agent."""

    claim_id: str


@dataclass
class DispatchContext:
    """What the dispatcher's nodes work with: the run, the claims the agent's
    service is resuming after a sign-off, and `work`, its one way to the claim
    agent."""

    run_id: str
    resuming: set[str]
    work: Callable[[str, str], str]


def list_claims(state: Dispatch, runtime: Runtime[DispatchContext]) -> dict[str, Any]:
    """List the run's claims to work, less any being resumed, and record them with
    the run."""
    run_id, resuming = runtime.context.run_id, runtime.context.resuming
    claim_ids = [c for c in api.list_claims_to_work(run_id) if c not in resuming]
    api.record_run_claims(run_id, claim_ids)
    return {"claims": claim_ids}


def fan_out(state: Dispatch) -> list[Send] | str:
    """Send each claim to a claim agent, or finish the run when there are none."""
    sends = [Send("work_claim", ClaimToWork(claim_id=c)) for c in state["claims"]]
    return sends or "finish_run"


def left(claim_id: str, error: Exception) -> str:
    """Leave a claim as it stands for the next dispatch, and say why in a line."""
    reason = f"{type(error).__name__}: {str(error).partition(chr(10))[0]}"
    line = f"{claim_id}  left for the next dispatch: {reason}"
    logger.warning(line)
    return line


def last_try(runtime: Runtime[DispatchContext]) -> bool:
    """Say whether the worker is on its last try under its retry policy."""
    info = runtime.execution_info
    return info is not None and info.node_attempt >= RETRY.max_attempts


def work_claim(state: ClaimToWork, runtime: Runtime[DispatchContext]) -> dict[str, Any]:
    """Work one claim, and once more when its first attempt fails and puts it back
    in the queue. A rate limit or a timeout goes to the retry policy, which waits
    and runs this again to carry the claim on, until the last try. That try, and
    any other error, leave the claim as it stands, so no claim stops the
    dispatch."""
    claim_id = state["claim_id"]
    work, run_id = runtime.context.work, runtime.context.run_id
    try:
        lines = [work(claim_id, run_id)]
        if api.get_claim(claim_id)["status"] == "waiting":
            lines.append(work(claim_id, run_id))
    except Exception as error:
        if isinstance(error, TRANSIENT) and not last_try(runtime):
            raise
        lines = [left(claim_id, error)]
    return {"lines": lines}


def finish_run(state: Dispatch, runtime: Runtime[DispatchContext]) -> dict[str, Any]:
    """Finish the run, once every claim agent is done."""
    api.finish_run(runtime.context.run_id)
    return {}


@cache
def dispatcher() -> CompiledStateGraph[Any, Any, Any, Any]:
    """Build the dispatcher once per process."""
    builder = StateGraph(Dispatch, context_schema=DispatchContext)
    builder.add_node("list_claims", list_claims)
    builder.add_node("work_claim", work_claim, retry_policy=RETRY)
    builder.add_node("finish_run", finish_run)
    builder.add_edge(START, "list_claims")
    builder.add_conditional_edges("list_claims", fan_out, ["work_claim", "finish_run"])
    builder.add_edge("work_claim", "finish_run")
    builder.add_edge("finish_run", END)
    return builder.compile()


def dispatch(
    run_id: str, n: int, resuming: set[str], work: Callable[[str, str], str]
) -> list[str]:
    """Work a run's claims with up to n claim agents at once, and return each
    claim's line."""
    context = DispatchContext(run_id, resuming, work)
    start: Dispatch = {"claims": [], "lines": []}
    result = dispatcher().invoke(start, {"max_concurrency": n}, context=context)
    return result["lines"]
