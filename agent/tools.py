"""The UnderCover Agent's tools: the claim agent's and the queue agent's.

Each tool is named after the backend operation it calls and returns the backend's
JSON as text, apart from `work_claim`, which hands a claim to a new claim agent.
The queue agent's tools work within the run in their RunContext.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from langchain.tools import ToolRuntime, tool

from agent import api
from agent.api import Benefit, Document, Line, Todo


@dataclass
class RunContext:
    """The queue agent's run, and how it hands a claim to a new claim agent."""

    run_id: str
    work_claim: Callable[[str], str]


def text(data: Any) -> str:
    """Write the backend's JSON as text for the model."""
    return json.dumps(data, ensure_ascii=False)


@tool
def get_claim(claim_id: str) -> str:
    """Get one claim in full: the story, items, documents, status and any decision."""
    return text(api.get_claim(claim_id))


@tool
def get_policy(policy_id: str) -> str:
    """Get one policy: the plan, add-ons, purchase date, trip and travelers."""
    return text(api.get_policy(policy_id))


@tool
def get_claim_history(customer_id: str) -> str:
    """Get a customer's earlier claims."""
    return text(api.get_claim_history(customer_id))


@tool
def list_sections(document: Document) -> str:
    """List the sections of the policy wording or the claims manual: the number
    and title of each."""
    return text(api.list_sections(document))


@tool
def read_section(document: Document, number: int) -> str:
    """Read one section of the policy wording or the claims manual by its number."""
    return text(api.read_section(document, number))


@tool(parse_docstring=True)
def calculate_payout(
    policy_id: str, benefit: Benefit, lines: list[Line], paid_by_others: float
) -> str:
    """Work out the payout on an approved claim with UnderCover's payout rules.

    Args:
        policy_id: The customer's policy id
        benefit: The benefit the claim is paid under
        lines: The covered items and expenses, one for each line of the claim, with
            any excluded ones left out. A pair or a set counts as one item
        paid_by_others: Anything a carrier, hotel or other party has paid or
            refunded for the same loss, or 0

    Returns:
        The calculation, the payout and whether it needs a handler's sign-off
    """
    return text(api.calculate_payout(policy_id, benefit, lines, paid_by_others))


@tool
def record_decision(
    claim_id: str,
    decision: Literal["approve", "decline", "refer"],
    payout: float,
    section: str,
    reason: str,
) -> str:
    """Record the decision on a claim: the payout (0 unless approved), the section
    of the policy wording it rests on, and a reason of two or three sentences."""
    body = {
        "decision": decision,
        "payout": payout,
        "section": section,
        "reason": reason,
    }
    return text(api.record_decision(claim_id, body))


@tool
def pay_claim(claim_id: str, amount: float) -> str:
    """Pay the approved payout on a claim. A payout over the limit waits for a
    handler's sign-off, and the backend refuses it until then."""
    return text(api.pay_claim(claim_id, amount))


@tool
def list_claims() -> str:
    """List the claims queue in id order, with each claim's status and decision."""
    return text(api.list_claims())


@tool
def update_todos(todos: list[Todo], runtime: ToolRuntime[RunContext]) -> str:
    """Replace the run's to-do list with these items, each with its content
    and status."""
    return text(api.update_todos(runtime.context.run_id, todos))


@tool
def work_claim(claim_id: str, runtime: ToolRuntime[RunContext]) -> str:
    """Hand one claim to a new claim agent, and get back a line with the
    decision and payout, or what went wrong."""
    return runtime.context.work_claim(claim_id)


CLAIM_TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    list_sections,
    read_section,
    calculate_payout,
    record_decision,
    pay_claim,
]

QUEUE_TOOLS = [list_claims, update_todos, work_claim]
