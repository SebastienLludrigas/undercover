"""The Copilot's tools. Each is a thin layer over one of the app's operations,
called as the handler with the sign-in from the runtime context, and returns the
app's JSON as text. The context layer's seven are the claim agent's own tools,
on the Copilot's route. Each tool has a kind, the icon on its card."""

from dataclasses import dataclass, field
from typing import Any, Literal

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool

from agent.copilot import api
from agent.tools import (
    Route,
    describe_fields,
    get_claim_rules,
    get_plan,
    lookup_term,
    read_section,
    search_documents,
    search_reference_data,
    text,
)

Kind = Literal["claims", "customers", "context", "work", "memory", "action"]


@dataclass
class CopilotContext:
    """What the Copilot's nodes and tools work with: the handler's sign-in, kept
    out of the repr, the handler as the app gives them, the conversation and the
    turn, and the route to the context layer."""

    sign_in: str = field(repr=False)
    handler: dict[str, Any]
    conversation_id: str
    turn_id: int
    route: Route


Runtime = ToolRuntime[CopilotContext]


@tool
def list_claims(runtime: Runtime) -> str:
    """List the claims queue: each claim's customer, amount, status and decision."""
    return text(api.list_claims(runtime.context.sign_in))


@tool
def get_claim(claim_id: str, runtime: Runtime) -> str:
    """Get one claim in full: its story, status, decision, sign-off and payment."""
    return text(api.get_claim(runtime.context.sign_in, claim_id))


@tool
def list_steps(claim_id: str, runtime: Runtime) -> str:
    """List the claim agent's steps on a claim: its lookups, tool calls and refusals."""
    return text(api.list_steps(runtime.context.sign_in, claim_id))


@tool
def find_customers(name: str, runtime: Runtime) -> str:
    """Find the customers whose name holds any word of the name given, in any case."""
    return text(api.find_customers(runtime.context.sign_in, name))


@tool
def get_customer(customer_id: str, runtime: Runtime) -> str:
    """Get a customer: their policies, earlier claims and claims in our queue."""
    return text(api.get_customer(runtime.context.sign_in, customer_id))


@tool
def get_policy(policy_id: str, runtime: Runtime) -> str:
    """Get one policy: the plan, add-ons, purchase date, trip and travelers."""
    return text(api.get_policy(runtime.context.sign_in, policy_id))


@tool
def get_latest_dispatch(runtime: Runtime) -> str:
    """Get the latest dispatch: its status, claims, model cost, time and summary."""
    return text(api.get_latest_dispatch(runtime.context.sign_in))


@tool
def list_evaluations(runtime: Runtime) -> str:
    """List the evaluations, newest first, each with its set, status and measures."""
    return text(api.list_evaluations(runtime.context.sign_in))


@tool
def get_settings(runtime: Runtime) -> str:
    """Get the settings: the approval limit, the objectives and the claim agents."""
    return text(api.get_settings(runtime.context.sign_in))


CONTEXT_TOOLS: list[BaseTool] = [
    lookup_term,
    describe_fields,
    get_plan,
    get_claim_rules,
    search_reference_data,
    search_documents,
    read_section,
]

BY_KIND: dict[Kind, list[BaseTool]] = {
    "claims": [list_claims, get_claim, list_steps],
    "customers": [find_customers, get_customer, get_policy],
    "work": [get_latest_dispatch, list_evaluations, get_settings],
    "context": CONTEXT_TOOLS,
}

COPILOT_TOOLS = [found for tools in BY_KIND.values() for found in tools]

KINDS: dict[str, Kind] = {
    found.name: kind for kind, tools in BY_KIND.items() for found in tools
}
