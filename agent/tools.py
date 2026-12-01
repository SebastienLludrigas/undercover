"""The claim agent's tools, and the improver's.

Each claim tool is a thin layer over an operation on the claim's route, the Gateway
or the direct route, named after it, and returns its JSON as text. It fills in what
the agent knows from its runtime context: the claim's id, its policy and its
customer, so the model acts only on its own claim and reads only its own customer's
data (claims manual section 11). `record_decision` also puts the decision and the
claim's status in the claim graph's state. Each of the context layer's tools also
gives, as its artifact, a lookup: what was looked up and the files it came from.
`search_memory` searches the claim run's memory of the customer, outside the route,
and gives what it found as its artifact.
The improver's tools have the lab's names, and what they need from the round comes
through its runtime context.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

from botocore.exceptions import BotoCoreError, ClientError
from langchain.tools import ToolRuntime, tool
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import ToolMessage
from langchain_core.tools import ToolException
from langgraph.store.base import SearchItem
from langgraph.types import Command

from agent import improver_api
from agent.api import Benefit, Line
from agent.direct import Direct
from agent.gateway import Gateway

Route = Direct | Gateway

Document = Literal["policy_wording", "claims_manual"]
Lookup = tuple[str, dict[str, Any]]


@dataclass
class ClaimContext:
    """What the claim graph's nodes and tools work with: the model, instructions
    and number of a version of the configuration, the claim with its policy and
    customer, whether it is an evaluation's copy, the route to its tools, and the
    run and round the work happens in, if any."""

    model: BaseChatModel
    instructions: str
    version: int
    claim_id: str
    policy_id: str
    customer_id: str
    copy: bool
    route: Route
    run_id: str | None
    round_id: str | None = None


def text(data: Any) -> str:
    """Write the backend's JSON as text for the model."""
    return json.dumps(data, ensure_ascii=False)


def claim_as_read(claim: dict[str, Any]) -> dict[str, Any]:
    """The claim as the agent reads it, without the decisions handlers sent back:
    a handler's note reaches the model only as the handler's message, never as
    part of the customer's claim."""
    return {key: value for key, value in claim.items() if key != "sent_back_decisions"}


@tool
def get_claim(runtime: ToolRuntime[ClaimContext]) -> str:
    """Get the claim you are working in full: the story, items, documents, status
    and any decision."""
    context = runtime.context
    return text(claim_as_read(context.route.get_claim(context.claim_id)))


@tool
def get_policy(runtime: ToolRuntime[ClaimContext]) -> str:
    """Get the policy the claim is made under: the plan, add-ons, purchase date,
    trip and travelers."""
    context = runtime.context
    return text(context.route.get_policy(context.policy_id))


@tool
def get_claim_history(runtime: ToolRuntime[ClaimContext]) -> str:
    """Get the customer's earlier claims."""
    context = runtime.context
    return text(context.route.get_claim_history(context.customer_id))


@runtime_checkable
class Routed(Protocol):
    """A runtime context with a route to the context layer's tools: the claim
    agent's and the Copilot's. Checkable at run time, since pydantic builds each
    tool's schema with an isinstance check of its context."""

    route: Route


def look_up(runtime: ToolRuntime[Routed], tool: str, what: str, **args: Any) -> Lookup:
    """Call one of the context layer's tools on the claim's route, and give its
    answer with the lookup: the tool, what was looked up and the files it came
    from, each with its system, owner and review date."""
    answer = json.loads(runtime.context.route.context(tool, args))
    return text(answer), {"tool": tool, "what": what, "sources": answer["sources"]}


@tool(response_format="content_and_artifact")
def lookup_term(term: str, runtime: ToolRuntime[Routed]) -> Lookup:
    """Define a term of the policy wording, with the sections it comes from."""
    return look_up(runtime, "lookup_term", f'the term "{term}"', term=term)


@tool(response_format="content_and_artifact")
def describe_fields(
    record: Literal["claim", "policy", "previous_claim"],
    runtime: ToolRuntime[Routed],
) -> Lookup:
    """Describe what each field of a claim, a policy or a previous claim means."""
    what = f"the fields of a {record.replace('_', ' ')}"
    return look_up(runtime, "describe_fields", what, record=record)


@tool(response_format="content_and_artifact")
def get_plan(
    plan: Literal["economy", "premium", "first"], runtime: ToolRuntime[Routed]
) -> Lookup:
    """Get a plan's limits, waiting periods and deductible, and the add-ons."""
    return look_up(runtime, "get_plan", f"the {plan} plan", plan=plan)


@tool(response_format="content_and_artifact")
def get_claim_rules(runtime: ToolRuntime[Routed]) -> Lookup:
    """Get the rules claims operations applies to every claim."""
    return look_up(runtime, "get_claim_rules", "the claim rules")


@tool(response_format="content_and_artifact")
def search_reference_data(query: str, runtime: ToolRuntime[Routed]) -> Lookup:
    """Find outside facts, such as storms, strikes and prices, containing every
    word of the query."""
    what = f'a search for "{query}"'
    return look_up(runtime, "search_reference_data", what, query=query)


@tool(response_format="content_and_artifact")
def search_documents(query: str, runtime: ToolRuntime[Routed]) -> Lookup:
    """Find the sections of the policy wording and the claims manual whose title or
    text contains every word of the query."""
    what = f'a search for "{query}"'
    return look_up(runtime, "search_documents", what, query=query)


@tool(response_format="content_and_artifact")
def read_section(
    document: Document, number: int, runtime: ToolRuntime[Routed]
) -> Lookup:
    """Read one numbered section of the policy wording or the claims manual."""
    what = f"section {number} of the {document.replace('_', ' ')}"
    return look_up(runtime, "read_section", what, document=document, number=number)


MEMORIES = 5
"""The most memories one search of memory gives."""


def of_this_claim(memory: SearchItem, context: ClaimContext) -> bool:
    """Whether a memory is the summary of the claim being worked, which AgentCore
    keeps under the claim's own namespace."""
    namespace = f"/customers/{context.customer_id}/claims/{context.claim_id}"
    return namespace in (path.rstrip("/") for path in memory.value["namespaces"])


@tool(response_format="content_and_artifact")
def search_memory(query: str, runtime: ToolRuntime[ClaimContext]) -> Lookup:
    """Search what we remember about this claim's customer from their earlier
    claims."""
    context = runtime.context
    store = runtime.store
    if store is None:
        raise ToolException("There is no memory to search on this claim.")
    try:
        memories = store.search(
            ("customers", context.customer_id), query=query, limit=MEMORIES
        )
    except (BotoCoreError, ClientError) as error:
        raise ToolException(f"Memory couldn't be searched: {error}") from error
    found = [m.value["content"] for m in memories if not of_this_claim(m, context)]
    return text(found), {"query": query, "found": found}


@tool(parse_docstring=True)
def calculate_payout(
    benefit: Benefit,
    lines: list[Line],
    paid_by_others: float,
    runtime: ToolRuntime[ClaimContext],
) -> str:
    """Work out the payout on the claim, if approved, with UnderCover's payout rules.

    Args:
        benefit: The benefit the claim is paid under
        lines: The covered items and expenses, one for each line of the claim, with
            any excluded ones left out. A pair or a set counts as one item
        paid_by_others: Anything a carrier, hotel or other party has paid or
            refunded for the same loss, or 0

    Returns:
        The calculation, the payout and whether it needs a handler's sign-off
    """
    context = runtime.context
    return text(
        context.route.calculate_payout(context.claim_id, benefit, lines, paid_by_others)
    )


@tool
def record_decision(
    decision: Literal["approve", "decline", "refer"],
    payout: float,
    section: str,
    reason: str,
    runtime: ToolRuntime[ClaimContext],
) -> Command[Any]:
    """Record the decision on the claim you are working: the payout (0 unless
    approved), the section of the policy wording it rests on, and a reason of two
    or three sentences."""
    body = {
        "decision": decision,
        "payout": payout,
        "section": section,
        "reason": reason,
        "decided_by": f"UnderCover Agent, version {runtime.context.version}",
    }
    claim = runtime.context.route.record_decision(runtime.context.claim_id, body)
    reply = ToolMessage(
        text(claim_as_read(claim)),
        tool_call_id=runtime.tool_call_id,
        name="record_decision",
    )
    update = {
        "decision": claim["decision"],
        "status": claim["status"],
        "messages": [reply],
    }
    return Command(update=update)


CLAIM_TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    lookup_term,
    describe_fields,
    get_plan,
    get_claim_rules,
    search_reference_data,
    search_documents,
    read_section,
    calculate_payout,
    record_decision,
]


@dataclass
class ImproverContext:
    """What the improver's tools need from its round: its id, its models allowed,
    and `evaluate`, its one way to run an evaluation of a version on a set, which
    returns the backend's refusal to open it, if any."""

    round_id: str
    models_allowed: dict[str, Any]
    evaluate: Callable[[int, str], str | None]


ROUND_EVALUATIONS = ["evaluation", "held_out", "held_out"]
"""A new version's evaluations, in order."""


def is_allowed(models_allowed: dict[str, Any], model: str, effort: str) -> bool:
    """Whether a model at a reasoning effort is among the models allowed."""
    return effort in models_allowed.get(model, {}).get("reasoning_efforts", [])


@tool(parse_docstring=True)
def read_results(runtime: ToolRuntime[ImproverContext]) -> str:
    """Read the current version of the claim agent's configuration, its scores,
    its mistakes and weakest explanations on the evaluation set, the earlier
    rounds, the objectives, the rule, what's left of the spending limit and the
    models allowed."""
    return text(improver_api.get_results(runtime.context.round_id))


@tool(parse_docstring=True)
def propose_change(
    instructions: str,
    model: str,
    reasoning_effort: str,
    reason: str,
    runtime: ToolRuntime[ImproverContext],
) -> str:
    """Propose a new version of the claim agent's configuration. A handler
    approves or rejects it before it is tried.

    Args:
        instructions: The claim agent's complete instructions
        model: One of the models allowed
        reasoning_effort: A reasoning effort allowed for that model
        reason: Why this change should improve the scores
    """
    if not is_allowed(runtime.context.models_allowed, model, reasoning_effort):
        allowed = "Choose from the models allowed."
        return f"{model} at {reasoning_effort} isn't allowed. {allowed}"
    found = improver_api.get_round(runtime.context.round_id)
    return f"Approved as version {found['version']}. Run the evaluation next."


@tool(parse_docstring=True)
def run_evaluation(runtime: ToolRuntime[ImproverContext]) -> str:
    """Run the version this round tries once on the evaluation set and twice on
    the held-out set, then keep it or roll it back by the rule."""
    round_id = runtime.context.round_id
    found = improver_api.get_round(round_id)
    if found["version"] is None or found["verdict"] is not None:
        return "There's no new version to evaluate. Propose a change first."
    refusal = ""
    for eval_set in ROUND_EVALUATIONS:
        refused = runtime.context.evaluate(found["version"], eval_set)
        if refused:
            refusal = f"{refused}. "
            break
    judged = improver_api.record_verdict(round_id)
    scores = {k: judged[k] for k in ["held_out_before", "held_out_after"]}
    verdict = "Kept" if judged["verdict"] == "kept" else "Rolled back"
    said = f"{verdict} version {judged['version']}: {judged['why']}."
    return f"{refusal}{said}\n{text(scores)}"


@tool(parse_docstring=True)
def propose_recipe(recipe: str, reason: str) -> str:
    """Propose a new version of your recipe for improving the claim agent. A
    handler approves or rejects it before it is kept.

    Args:
        recipe: The complete new recipe
        reason: What this round showed, and why the new recipe should lead to
            better changes
    """
    return f"Approved as recipe version {improver_api.get_current_recipe()['version']}."


IMPROVER_TOOLS = [read_results, propose_change, run_evaluation, propose_recipe]
