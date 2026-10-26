"""The claim agent: works one claim from a clean start and reports back in a line."""

import json
import uuid
from typing import Any

import httpx
from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from openai import OpenAIError

from agent import api, main
from agent.tools import TOOLS

RECURSION_LIMIT = 60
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


def record(claim_id: str, message: AnyMessage) -> None:
    """Record a message of the run as steps on the claim."""
    for step in steps(message):
        api.post(f"/api/claims/{claim_id}/steps", step).raise_for_status()


def run(claim_id: str, thread_id: str, llm: BaseChatModel) -> None:
    """Run a new claim agent on one claim, recording each step as it happens."""
    agent = create_agent(
        llm,
        tools=TOOLS,
        system_prompt=main.instructions()["claim"],
        middleware=[main.retry()],
        checkpointer=InMemorySaver(),
    )
    for update in agent.stream(
        {"messages": [{"role": "user", "content": f"Decide claim {claim_id}."}]},
        config={
            "configurable": {"thread_id": thread_id},
            "recursion_limit": RECURSION_LIMIT,
        },
        stream_mode="updates",
    ):
        for node in update.values():
            for message in node["messages"]:
                record(claim_id, message)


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
    response = api.post(f"/api/claims/{claim_id}/failure", {"error": error})
    status = response.raise_for_status().json()["status"]
    where = "back in the queue" if status == "waiting" else "left for a handler"
    return f"{claim_id}  failed: {error}; {where}"


def work_claim(claim_id: str, run_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one claim of a run with a new claim agent on a new thread, and report
    back in a line built from the backend's record of the claim."""
    thread_id = str(uuid.uuid4())
    body = {"thread_id": thread_id, "run_id": run_id}
    started = api.post(f"/api/claims/{claim_id}/start", body)
    if started.is_error:
        return f"{claim_id}  {started.json()['detail']}"
    error = NO_DECISION
    try:
        run(claim_id, thread_id, llm or main.model())
    except (httpx.HTTPError, OpenAIError, GraphRecursionError) as raised:
        error = str(raised).splitlines()[0]
    claim = api.get(f"/api/claims/{claim_id}").raise_for_status().json()
    return fail(claim_id, error) if claim["status"] == "in_progress" else outcome(claim)
