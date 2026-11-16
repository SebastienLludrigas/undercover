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
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage

from agent import api, harness

NO_DECISION = "the agent finished without a decision"


def steps(message: AnyMessage) -> list[dict[str, str]]:
    """Turn one message of the run into the steps the dashboard shows."""
    if isinstance(message, ToolMessage):
        result = {"name": message.name, "content": message.text}
        return [{"kind": "tool_result", "content": json.dumps(result)}]
    found = [{"kind": "message", "content": message.text}] if message.text else []
    if isinstance(message, AIMessage):
        calls = [{"name": c["name"], "args": c["args"]} for c in message.tool_calls]
        found += [{"kind": "tool_call", "content": json.dumps(c)} for c in calls]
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


def record(claim_id: str, messages: Iterator[AnyMessage]) -> None:
    """Record each message of the claim agent's run as steps on the claim."""
    for message in messages:
        for step in steps(message):
            api.record_step(claim_id, step)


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
    claim_id: str, run_id: str | None, run: Callable[[], Iterator[AnyMessage]]
) -> str:
    """Run the claim graph in a timed stretch, recording its messages as steps on
    the claim, and report back in a line built from the backend's record of the
    claim. A rate limit or a timeout is raised for the caller to wait out. After any
    other error, or with no decision, the claim is failed; a claim with a decision
    never is. An evaluation's copy held for a sign-off is finished, so its progress
    is cleared."""
    error = NO_DECISION
    try:
        with stretch(claim_id, run_id):
            harness.in_own_trace(lambda: record(claim_id, run()))
    except harness.TRANSIENT:
        raise
    except Exception as raised:
        error = f"{type(raised).__name__}: {str(raised).splitlines()[0]}"
    claim = api.get_claim(claim_id)
    if claim["copy_of"] and claim["status"] == "waiting_for_sign_off":
        harness.clear_progress(claim["thread_id"])
    return outcome(claim) if claim["decision"] else fail(claim_id, error)


def context(
    run_id: str | None,
    llm: BaseChatModel | None,
    instructions: str | None,
    round_id: str | None,
) -> harness.ClaimContext:
    """The claim agent's model and instructions, as the run's version gives them,
    or the current version's for what isn't given, with its run and round."""
    if llm is not None and instructions is not None:
        return harness.ClaimContext(llm, instructions, run_id, round_id)
    current = api.get_current_version()
    return harness.ClaimContext(
        llm or harness.model(current),
        instructions or current["instructions"],
        run_id,
        round_id,
    )


def work(
    claim_id: str,
    run_id: str | None,
    llm: BaseChatModel | None = None,
    instructions: str | None = None,
    round_id: str | None = None,
) -> str:
    """Work one claim, in a run or in none and in a run's round if any, with a
    version's model and instructions, and report back in a line: carry a claim in
    progress on, on its thread and as the same attempt, or start a waiting claim on
    a new thread. The backend refuses to start any other claim, and the line says
    why. A rate limit or a timeout leaves the claim in progress and is raised for
    the caller to wait out."""
    claim = api.get_claim(claim_id)
    agent = context(run_id, llm, instructions, round_id)
    if claim["status"] == "in_progress":
        return report(
            claim_id, run_id, lambda: harness.carry_on_claim_agent(agent, claim)
        )
    thread_id = str(uuid.uuid4())
    try:
        api.start_claim(claim_id, thread_id, run_id)
    except httpx.HTTPStatusError as refusal:
        return f"{claim_id}  {refusal.response.json()['detail']}"
    return report(
        claim_id, run_id, lambda: harness.run_claim_agent(agent, claim_id, thread_id)
    )
