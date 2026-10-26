"""The queue agent: plans a run as a to-do list, hands each claim to a new claim
agent, and finishes with a summary for the handlers."""

from collections.abc import Iterator
from typing import Any, Literal, TypedDict

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, AgentState, after_model
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, tool
from langgraph.runtime import Runtime

from agent import api, claim, main

STEPS_PER_CLAIM = 20


class Todo(TypedDict):
    content: str
    status: Literal["to_do", "in_progress", "done", "left_for_handler"]


def tools(run_id: str, claim_llm: BaseChatModel | None) -> list[BaseTool]:
    """Return the queue agent's tools, working within its run."""

    @tool
    def list_claims() -> str:
        """List the claims queue in id order, with each claim's status and decision."""
        return api.get("/api/claims").text

    @tool
    def update_todos(todos: list[Todo]) -> str:
        """Replace the run's to-do list with these items, each with its content
        and status."""
        return api.put(f"/api/runs/{run_id}/todos", {"todos": todos}).text

    @tool
    def work_claim(claim_id: str) -> str:
        """Hand one claim to a new claim agent, and get back a line with the
        decision and payout, or what went wrong."""
        return claim.work_claim(claim_id, run_id, claim_llm)

    return [list_claims, update_todos, work_claim]


def missed_claims(run_id: str) -> AgentMiddleware:
    """Return a check that sends the agent back to work when it is about to
    finish while its run still has claims to work."""

    @after_model(can_jump_to=["model"])
    def check_missed_claims(
        state: AgentState, runtime: Runtime
    ) -> dict[str, Any] | None:
        last = state["messages"][-1]
        if isinstance(last, AIMessage) and last.tool_calls:
            return None
        run = api.get(f"/api/runs/{run_id}").raise_for_status().json()
        if not run["remaining"]:
            return None
        reminder = (
            f"Your run still has claims to work: {', '.join(run['remaining'])}. "
            "Work them before you finish."
        )
        return {"messages": [HumanMessage(reminder)], "jump_to": "model"}

    return check_missed_claims


def work_queue(
    run_id: str,
    llm: BaseChatModel | None = None,
    claim_llm: BaseChatModel | None = None,
) -> Iterator[str]:
    """Run the queue agent over a run, yielding each claim's line as it comes back,
    then the summary, which is recorded on the run."""
    cap = api.get(f"/api/runs/{run_id}").raise_for_status().json()["cap"]
    agent = create_agent(
        llm or main.model(),
        tools=tools(run_id, claim_llm),
        system_prompt=main.instructions()["queue"],
        middleware=[main.retry(), missed_claims(run_id)],
    )
    task = f"Work the waiting claims in the queue, at most {cap} claims."
    summary = ""
    for update in agent.stream(
        {"messages": [{"role": "user", "content": task}]},
        config={"recursion_limit": STEPS_PER_CLAIM * (cap + 1)},
        stream_mode="updates",
    ):
        for node in update.values():
            for message in (node or {}).get("messages", []):
                if isinstance(message, ToolMessage) and message.name == "work_claim":
                    yield message.text
                elif isinstance(message, AIMessage):
                    summary = message.text
    api.post(f"/api/runs/{run_id}/finish", {"summary": summary}).raise_for_status()
    yield summary
