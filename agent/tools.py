"""The agent's tools, each named after the backend operation it calls.

A tool returns the backend's JSON as text. When the backend refuses a request,
the tool returns its error message, so the model can read it and carry on.
"""

from typing import Literal

from langchain_core.tools import tool

from agent import api

Document = Literal["policy_wording", "claims_manual"]


@tool
def get_claim(claim_id: str) -> str:
    """Get one claim in full: the story, items, documents, status and any decision."""
    return api.get(f"/api/claims/{claim_id}").text


@tool
def get_policy(policy_id: str) -> str:
    """Get one policy: the plan, add-ons, purchase date, trip and travelers."""
    return api.get(f"/api/policies/{policy_id}").text


@tool
def get_claim_history(customer_id: str) -> str:
    """Get a customer's earlier claims."""
    return api.get(f"/api/customers/{customer_id}/claims").text


@tool
def list_sections(document: Document) -> str:
    """List the sections of the policy wording or the claims manual: the number
    and title of each."""
    return api.get(f"/api/documents/{document}/sections").text


@tool
def read_section(document: Document, number: int) -> str:
    """Read one section of the policy wording or the claims manual by its number."""
    return api.get(f"/api/documents/{document}/sections/{number}").text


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
    return api.post(f"/api/claims/{claim_id}/decision", body).text


@tool
def pay_claim(claim_id: str, amount: float) -> str:
    """Pay the approved payout on a claim. A payout over the limit waits for a
    handler's sign-off, and the backend refuses it until then."""
    return api.post(f"/api/claims/{claim_id}/payment", {"amount": amount}).text


TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    list_sections,
    read_section,
    record_decision,
    pay_claim,
]
