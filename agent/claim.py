"""Working one claim: the claim graph decides a waiting claim from a clean start on
a new thread, or carries a claim in progress on where it stopped. Every step is
recorded on the claim, each stretch of work is timed, and the work is reported
back in a line."""

import json
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import httpx
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage

from agent import api, harness
from agent.tools import Route

NO_DECISION = "the agent finished without a decision"


def tool_steps(message: ToolMessage, route: Route) -> list[api.Step]:
    """Turn a tool's result into steps: a refusal, marked when the Gateway refused
    it, or the result, then the context layer's lookup or the memory search if it
    gave one."""
    name = route.name(message.name or "")
    if message.status == "error":
        gateway = message.artifact == harness.REFUSED_BY_GATEWAY
        return [harness.refusal_step(name, message.text, gateway)]
    result = {"name": name, "content": message.text}
    found: list[api.Step] = [{"kind": "tool_result", "content": json.dumps(result)}]
    if message.artifact is not None:
        kind = "memory_search" if message.name == "search_memory" else "lookup"
        found.append({"kind": kind, "content": json.dumps(message.artifact)})
    return found


def steps(message: AnyMessage, route: Route) -> list[api.Step]:
    """Turn one message of the run into the steps the dashboard shows, each tool
    by the name it shows by on the route. A handler's message is the app's step,
    recorded with the send back."""
    if isinstance(message, HumanMessage):
        return []
    if isinstance(message, ToolMessage):
        return tool_steps(message, route)
    found: list[api.Step] = []
    if message.text:
        found.append({"kind": "message", "content": message.text})
    if isinstance(message, AIMessage):
        for call in message.tool_calls:
            shown = {"name": route.name(call["name"]), "args": call["args"]}
            found.append({"kind": "tool_call", "content": json.dumps(shown)})
    return found


def outcome(claim: dict[str, Any]) -> str:
    """Describe a decided claim in a line, such as `CLM-1001  approve  $420.00`."""
    decision = claim["decision"]
    line = f"{claim['claim_id']}  {decision['decision']}  ${decision['payout']:,.2f}"
    if claim["status"] == "waiting_for_sign_off":
        return f"{line}  waiting for sign-off"
    if decision["decision"] == "approve" and claim["payment"] is None:
        return f"{line}  not paid"
    return line


def fail(claim_id: str, error: str) -> str:
    """Record a failed claim, and say whether it is back in the queue or left for
    a handler."""
    status = api.fail_claim(claim_id, error)["status"]
    where = "back in the queue" if status == "waiting" else "left for a handler"
    return f"{claim_id}  failed: {error}; {where}"


def record(context: harness.ClaimContext, messages: Iterator[AnyMessage]) -> None:
    """Record each message of the claim agent's run as steps on its claim."""
    for message in messages:
        for step in steps(message, context.route):
            api.record_step(context.claim_id, step)


@contextmanager
def stretch(claim_id: str, run_id: str | None) -> Iterator[None]:
    """Time a stretch of work on a claim and record it with its run, even when it
    ends in an error."""
    started_at = datetime.now(UTC).isoformat(timespec="seconds")
    began = time.monotonic()
    try:
        yield
    finally:
        seconds = round(time.monotonic() - began, 3)
        body = {"run_id": run_id, "started_at": started_at, "seconds": seconds}
        api.record_work_time(claim_id, body)


def report(
    context: harness.ClaimContext, run: Callable[[], Iterator[AnyMessage]]
) -> str:
    """Run the claim graph in a timed stretch, recording its messages as steps on
    the claim, and report back in a line built from the backend's record of the
    claim. A rate limit or a timeout is raised for the caller to wait out. After any
    other error, or with no decision, the claim is failed; a claim with a decision
    never is."""
    claim_id, error = context.claim_id, NO_DECISION
    try:
        with stretch(claim_id, context.run_id):
            harness.in_own_trace(lambda: record(context, run()))
    except harness.TRANSIENT:
        raise
    except Exception as raised:
        error = f"{type(raised).__name__}: {str(raised).splitlines()[0]}"
    claim = api.get_claim(claim_id)
    return outcome(claim) if claim["decision"] else fail(claim_id, error)


def context(
    claim: dict[str, Any],
    run_id: str | None,
    llm: BaseChatModel | None,
    version: dict[str, Any] | None,
    round_id: str | None,
) -> harness.ClaimContext:
    """The claim agent's context for a claim: the run's version of the
    configuration, or the current one, with its model unless one is given, the
    claim's ids, whether it is a copy, the route to its tools, and the run and
    round."""
    version = version or api.get_current_version()
    return harness.ClaimContext(
        model=llm or harness.model(version),
        instructions=version["instructions"],
        version=version["version"],
        claim_id=claim["claim_id"],
        policy_id=claim["policy_id"],
        customer_id=claim["customer_id"],
        copy=claim["copy_of"] is not None,
        route=harness.claim_route(),
        run_id=run_id,
        round_id=round_id,
    )


def work(
    claim_id: str,
    run_id: str | None,
    llm: BaseChatModel | None = None,
    version: dict[str, Any] | None = None,
    round_id: str | None = None,
) -> str:
    """Work one claim, in a run or in none and in a run's round if any, with a
    version of the configuration and its model, and report back in a line: carry a
    claim in progress on, on its thread and as the same attempt, take a claim a
    handler sent back and carry it on with the note, or start a waiting claim on a
    new thread. The backend refuses to start any other claim, and the
    line says why. A rate limit or a timeout leaves the claim in progress and is
    raised for the caller to wait out."""
    claim = api.get_claim(claim_id)
    agent = context(claim, run_id, llm, version, round_id)
    if claim["status"] == "sent_back":
        try:
            api.take_sent_back_claim(claim_id, run_id)
        except httpx.HTTPStatusError:
            return f"{claim_id}  taken by a resume"
    if claim["status"] in ("in_progress", "sent_back"):
        return carry_on(agent, claim)
    thread_id = str(uuid.uuid4())
    try:
        api.start_claim(claim_id, thread_id, run_id)
    except httpx.HTTPStatusError as refusal:
        return f"{claim_id}  {refusal.response.json()['detail']}"
    store = harness.memory_store(claim)
    return report(agent, lambda: harness.run_claim_agent(agent, thread_id, store))


def carry_on(agent: harness.ClaimContext, claim: dict[str, Any]) -> str:
    """Carry a claim on where its thread stopped, and report back in a line."""
    store = harness.memory_store(claim)
    return report(agent, lambda: harness.carry_on_claim_agent(agent, claim, store))


def resume(claim_id: str) -> str:
    """Carry a paused claim on with the handler's answer in the app's record, in no
    run, with the current version, and report back in a line."""
    claim = api.get_claim(claim_id)
    return carry_on(context(claim, None, None, None, None), claim)
