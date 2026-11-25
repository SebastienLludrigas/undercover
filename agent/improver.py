"""The improver, the sixth part: a round's workflow. It opens the round, runs the
first evaluations the current version still needs, then runs the improver until
it pauses on a proposal for a handler or finishes. A handler's decision resumes
it."""

import logging
import uuid
from functools import partial
from typing import Any

import httpx
from langchain.agents.middleware import InputAgentState
from langchain_core.messages import HumanMessage
from langgraph.types import Command

from agent import api, claim, dispatcher, harness, improver_api
from agent.tools import ImproverContext

logger = logging.getLogger("uvicorn.error")

INSTRUCTIONS = """You improve the configuration of UnderCover's claim agent, an AI \
agent that decides travel insurance claims. Your goal is a better version of its \
configuration by UnderCover's rule, within your round's spending limit.

The claim agent's configuration is its instructions, its model and its reasoning \
effort. It works from its instructions, the claim, the customer's policy and their \
earlier claims (`get_claim`, `get_policy`, `get_claim_history`), and UnderCover's \
context layer: what terms and fields mean (`lookup_term`, `describe_fields`), the \
plans (`get_plan`), the claim rules (`get_claim_rules`), reference data \
(`search_reference_data`), and the policy wording and the claims manual, which it \
searches and reads section by section (`search_documents`, `read_section`). It \
works out a payout with `calculate_payout` and records its decision with \
`record_decision`. In a dispatch it also has `search_memory`, what we remember of \
the customer's earlier claims; evaluations have no memory, so their scores never \
depend on it.

A change must help on claims you haven't seen, so it never names a claim. Nothing \
you propose takes effect until a handler approves it, and a handler who rejects a \
proposal says why.

Follow your recipe.

# Your recipe

{recipe}
"""

START = "Please carry out one round of your recipe."


def evaluate(found: dict[str, Any], version: int, eval_set: str) -> str | None:
    """Run one of a round's whole-set evaluations of a version with the
    dispatcher, in a fresh context, and log its lines. Return the backend's
    refusal to open it, if it refuses."""
    configuration = api.get_version(version)
    settings = harness.model_settings(configuration)
    run_id = str(uuid.uuid4())
    n = found["settings"]["round_claim_agents"]
    evaluation = {"n": n, "eval_set": eval_set, "tiny": False}
    evaluation |= {"round_id": found["round_id"]}
    try:
        api.open_evaluation(run_id, version, settings, evaluation)
    except httpx.HTTPStatusError as refused:
        return api.refusal(refused)
    work = partial(
        claim.work,
        llm=harness.model(configuration),
        version=configuration,
        round_id=found["round_id"],
    )
    lines = harness.in_own_trace(lambda: dispatcher.dispatch(run_id, n, work))
    for line in lines:
        logger.info(line)
    return None


def context(found: dict[str, Any]) -> ImproverContext:
    """What the improver's tools need from its round."""
    return ImproverContext(
        found["round_id"],
        found["settings"]["models_allowed"],
        partial(evaluate, found),
    )


def improve(round_id: str, work: InputAgentState | Command[Any]) -> None:
    """Run the improver until it pauses on a proposal, recorded with the backend,
    or finishes, and then finish the round unless it was stopped. A proposal the
    backend refuses goes back to the improver as a rejection."""
    found = improver_api.get_round(round_id)
    instructions = INSTRUCTIONS.format(recipe=found["recipe"])
    state = harness.run_improver(instructions, context(found), found, work)
    if "__interrupt__" in state:
        request = state["__interrupt__"][0].value["action_requests"][0]
        args = request["args"]
        kind = "change" if request["name"] == "propose_change" else "recipe"
        content = {k: v for k, v in args.items() if k != "reason"}
        proposal = {"kind": kind, "content": content, "reason": args["reason"]}
        try:
            improver_api.record_proposal(round_id, proposal)
        except httpx.HTTPStatusError as refused:
            back = {"type": "reject", "message": api.refusal(refused)}
            improve(round_id, Command(resume={"decisions": [back]}))
    elif improver_api.get_round(round_id)["status"] == "open":
        improver_api.finish_round(round_id)


def open_round(started_by: str) -> dict[str, Any]:
    """Open a round on its own thread, and return it with the first evaluations
    the current version still needs."""
    body = {"round_id": str(uuid.uuid4()), "thread_id": str(uuid.uuid4())}
    return improver_api.open_round(body | {"started_by": started_by})


def first_stretch(opened: dict[str, Any]) -> None:
    """Run the first evaluations, stopping at the first refusal, then the
    improver."""
    version = api.get_current_version()["version"]
    for eval_set in opened["first_evaluations"]:
        refusal = evaluate(opened, version, eval_set)
        if refusal:
            logger.warning("%s", refusal)
            break
    improve(opened["round_id"], {"messages": [HumanMessage(START)]})


def go_on(round_id: str, decision: dict[str, Any]) -> None:
    """Resume the improver with a handler's decision on its proposal."""
    if decision["decision"] == "approve":
        resume = {"type": "approve"}
    else:
        resume = {"type": "reject", "message": decision["reason"]}
    improve(round_id, Command(resume={"decisions": [resume]}))
