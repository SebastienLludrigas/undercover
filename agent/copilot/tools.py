"""The Copilot's tools. Each is a thin layer over one of the app's operations,
called as the handler with the sign-in from the runtime context, and returns the
app's JSON as text. The context layer's seven are the claim agent's own tools,
on the Copilot's route. Each tool has a kind, the icon on its card.

Waiting on work reads the run in code every few seconds, never through the
model. Signing off is the graph's own: the tool here only refuses a sign-off
asked for among other calls. Checking the success criteria answers with the
table the code builds."""

from dataclasses import dataclass, field
from time import monotonic, sleep
from typing import Any, Literal

import httpx
from langchain.tools import ToolRuntime, tool
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, ToolException
from langgraph.types import Command

from agent.api import refusal
from agent.copilot import api, criteria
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

EvalSet = Literal["evaluation", "held_out"]

SIGN_OFF = "sign_off_claim"

ON_ITS_OWN = "Ask for a sign-off on its own"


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


POLL_SECONDS = 5
"""How often the Copilot reads a run it waits on."""

WAIT_SECONDS = 15 * 60
"""How long the Copilot waits on a run before it says the work is still going."""

FOLLOWED_ON = {"dispatch": "the claims queue page", "evaluation": "the Scoreboard"}
"""Where on the dashboard a handler follows a run still going."""

HELD_OUT_SET = "held_out"


def needs_a_handler(queue: list[dict[str, Any]]) -> dict[str, Any]:
    """What needs a handler in the queue: the payouts held for sign-off with their
    amounts, the claims referred, those left for a handler, and the claims sent
    back that the agent hasn't worked yet."""

    def ids(status: str) -> list[str]:
        return [claim["claim_id"] for claim in queue if claim["status"] == status]

    held = [
        {k: claim[k] for k in ("claim_id", "customer_name", "payout")}
        for claim in queue
        if claim["status"] == "waiting_for_sign_off"
    ]
    referred = [
        claim["claim_id"]
        for claim in queue
        if claim["status"] == "decided" and claim["decision"] == "refer"
    ]
    return {
        "held_for_sign_off": held,
        "referred": referred,
        "left_for_handler": ids("left_for_handler"),
        "sent_back_not_yet_worked": ids("sent_back"),
    }


def wait(sign_in: str, run_id: str) -> dict[str, Any]:
    """Read the run every few seconds, in code, until it's no longer running or the
    wait ends, and return it as last read."""
    ends = monotonic() + WAIT_SECONDS
    run = api.get_run(sign_in, run_id)
    while run["status"] == "running" and monotonic() < ends:
        sleep(POLL_SECONDS)
        run = api.get_run(sign_in, run_id)
    return run


def measures_of(sign_in: str, run_id: str) -> dict[str, Any]:
    """An evaluation's measures, as the scoreboard lists them."""
    found = api.list_evaluations(sign_in)
    return next(run for run in found if run["run_id"] == run_id)["scores"]


def unfinished(run: dict[str, Any]) -> str:
    """Why a run waited on has no outcome yet: still going and where to follow
    it, or stopped and why. Empty for a finished run."""
    kind = run["kind"]
    if run["status"] == "running":
        return f"The {kind} is still going. Follow it on {FOLLOWED_ON[kind]}."
    if run["status"] == "stopped":
        return f"The {kind} stopped: {run['stop_reason']}"
    return ""


def how_it_went(sign_in: str, run: dict[str, Any]) -> str:
    """A run waited on: why it has no outcome yet, or, finished, a dispatch's
    summary and what needs a handler, or an evaluation's measures."""
    if why := unfinished(run):
        return why
    if run["kind"] == "evaluation":
        measures = measures_of(sign_in, run["run_id"])
        return text({"run_id": run["run_id"], "measures": measures})
    queue = api.list_claims(sign_in)
    return text(
        {
            "run_id": run["run_id"],
            "summary": run["summary"],
            "needs_a_handler": needs_a_handler(queue),
        }
    )


@tool
def what_needs_a_handler(runtime: Runtime) -> str:
    """List what needs a handler: payouts held for sign-off, referrals and more."""
    return text(needs_a_handler(api.list_claims(runtime.context.sign_in)))


@tool
def wait_for_work(run_id: str, runtime: Runtime) -> str:
    """Wait for a dispatch or an evaluation to finish, then say how it went."""
    sign_in = runtime.context.sign_in
    return how_it_went(sign_in, wait(sign_in, run_id))


def claim_agents(sign_in: str, n: int | None) -> int:
    """The claim agents asked for, or else the number in our settings."""
    if n is not None:
        return n
    return api.get_settings(sign_in)["values"]["round_claim_agents"]


@tool
def start_dispatch(runtime: Runtime, n: int | None = None) -> str:
    """Start a dispatch of the queue with n claim agents, or the settings' number."""
    sign_in = runtime.context.sign_in
    return text(api.start_dispatch(sign_in, claim_agents(sign_in, n)))


@tool
def start_evaluation(
    eval_set: EvalSet, tiny: bool, runtime: Runtime, n: int | None = None
) -> str:
    """Start an evaluation of a set, whole or its tiny claims, with n claim agents."""
    sign_in = runtime.context.sign_in
    started = api.start_evaluation(sign_in, eval_set, tiny, claim_agents(sign_in, n))
    return text(started)


@tool
def send_back_claim(claim_id: str, note: str, runtime: Runtime) -> str:
    """Send a payout held for sign-off back to the agent, with a note on why."""
    return text(api.send_back_claim(runtime.context.sign_in, claim_id, note))


@tool
def sign_off_claim(claim_id: str) -> str:
    """Sign off a payout held for sign-off, after the handler confirms on a card."""
    raise ToolException(ON_ITS_OWN)


def evaluated(sign_in: str) -> tuple[dict[str, float] | None, str]:
    """Evaluate the whole held-out set with the settings' claim agents, and give its
    measures, or None and why there are none: refused at its start, failed on a
    read the app refused, stopped, or still going when the wait ends."""
    n = claim_agents(sign_in, None)
    try:
        started = api.start_evaluation(sign_in, HELD_OUT_SET, False, n)
    except httpx.HTTPStatusError as refused:
        return None, f"Our app refused to start the evaluation: {refusal(refused)}"
    try:
        run = wait(sign_in, started["run_id"])
        if why := unfinished(run):
            return None, why
        return measures_of(sign_in, run["run_id"]), ""
    except httpx.HTTPStatusError as refused:
        return None, f"The evaluation failed: {refusal(refused)}"


@tool
def check_success_criteria(runtime: Runtime) -> Command[Any]:
    """Check the three success criteria we agreed, on a new held-out evaluation."""
    sign_in = runtime.context.sign_in
    measures, why = evaluated(sign_in)
    settings = api.get_settings(sign_in)["values"]
    payouts = api.count_payouts_over_limit(sign_in)
    answer = criteria.report(measures, why, settings["objectives"]["accuracy"], payouts)
    message = ToolMessage(answer, tool_call_id=runtime.tool_call_id)
    return Command(update={"messages": [message], "criteria": answer})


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
    "claims": [list_claims, get_claim, list_steps, what_needs_a_handler],
    "customers": [find_customers, get_customer, get_policy],
    "work": [get_latest_dispatch, list_evaluations, get_settings, wait_for_work],
    "context": CONTEXT_TOOLS,
    "action": [
        start_dispatch,
        start_evaluation,
        send_back_claim,
        sign_off_claim,
        check_success_criteria,
    ],
}

COPILOT_TOOLS = [found for tools in BY_KIND.values() for found in tools]

KINDS: dict[str, Kind] = {
    found.name: kind for kind, tools in BY_KIND.items() for found in tools
}
