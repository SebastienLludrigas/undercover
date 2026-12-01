"""The backend's API, the claim agent's only way to the claims, runs and its
configuration. It has no way to the scores or the handlers' decisions.

Each function calls one backend operation and returns its JSON. When the backend
refuses a request, it raises httpx.HTTPStatusError with the backend's message.
"""

import os
from collections.abc import Mapping
from typing import Any, Literal, TypedDict

import httpx
from pydantic import BaseModel, Field

BACKEND_URL = "http://localhost:8000"
"""The backend's address when UNDERCOVER_API isn't set."""

Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str = Field(description="What the item or expense is")
    amount: float = Field(
        description="The total claimed for the line in US dollars, before any "
        "limits. For several items, the total for all of them"
    )
    quantity: int = Field(
        ge=1,
        description="How many separate items the line holds, such as 3 for three "
        "shirts. A pair or a set is one item",
    )
    kind: Literal[
        "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
    ] = Field(
        description="item: a belonging, or a pair or set that counts as one item. "
        "electronics: only a phone, tablet, laptop, camera or its lens, e-reader or "
        "smartwatch; any other device is an item. cash: cash that was lost or "
        "stolen. expense: any other cost with a receipt, such as a medical bill, a "
        "meal, a taxi, a fee or a prepaid trip cost. hotel: a hotel during a trip "
        "delay. meals_without_receipts: meals during a trip delay with no receipts."
    )
    nights: int = Field(description="For a hotel, the number of nights; otherwise 0")
    hours: float = Field(
        description="For meals without receipts, the length of the delay in hours; "
        "otherwise 0"
    )


StepKind = Literal[
    "screening",
    "tool_call",
    "tool_result",
    "lookup",
    "memory_search",
    "memory_save",
    "refusal",
    "message",
]


class Step(TypedDict):
    """One step of the agent's work on a claim, its content as text."""

    kind: StepKind
    content: str


def client() -> httpx.Client:
    """Return a client for the UnderCover backend at UNDERCOVER_API, read as it is
    built, or at BACKEND_URL. It retries a refused connection for about 7 seconds,
    while the backend comes up beside the agent's AgentCore app."""
    transport = httpx.HTTPTransport(retries=5)
    url = os.getenv("UNDERCOVER_API") or BACKEND_URL
    return httpx.Client(base_url=url, timeout=30, transport=transport)


def api_key() -> str:
    """Return the agent's API key, UNDERCOVER_API_KEY, or raise when it's missing."""
    key = os.getenv("UNDERCOVER_API_KEY")
    if not key:
        raise RuntimeError("UNDERCOVER_API_KEY is missing. Add it to .env")
    return key


def send(
    method: str, path: str, body: Any = None, headers: Mapping[str, str] | None = None
) -> Any:
    """Send a request to the backend's API with the headers given, and return its
    JSON."""
    with client() as http:
        response = http.request(method, f"/api{path}", json=body, headers=headers)
    return response.raise_for_status().json()


def request(method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:
    """Send a request to the backend's API with the agent's key, read as it is
    sent, and return its JSON."""
    return send(method, path, body, {"X-API-Key": api_key()})


def refusal(refused: httpx.HTTPStatusError) -> str:
    """Why the backend refused a request, in words: its detail, or each invalid
    field with what's wrong with it."""
    detail = refused.response.json()["detail"]
    if isinstance(detail, str):
        return detail
    return "; ".join(f"{error['loc'][-1]}: {error['msg']}" for error in detail)


def get_claim(claim_id: str) -> dict[str, Any]:
    """Get one claim in full, with its status, decision and payment."""
    return request("GET", f"/claims/{claim_id}")


def get_policy(policy_id: str) -> dict[str, Any]:
    """Get one policy."""
    return request("GET", f"/policies/{policy_id}")


def get_claim_history(customer_id: str) -> dict[str, Any]:
    """Get a customer's earlier claims."""
    return request("GET", f"/customers/{customer_id}/claims")


def calculate_payout(
    claim_id: str, benefit: Benefit, lines: list[Line], paid_by_others: float
) -> dict[str, Any]:
    """Work out the payout on a claim with UnderCover's payout rules; the backend
    keeps it for the claim's current attempt."""
    body = {
        "benefit": benefit,
        "lines": [line.model_dump() for line in lines],
        "paid_by_others": paid_by_others,
    }
    return request("POST", f"/claims/{claim_id}/payout", body)


def get_current_version() -> dict[str, Any]:
    """Get the current version of the claim agent's configuration: its
    instructions, model and reasoning effort."""
    return request("GET", "/versions/current")


def get_version(version: int) -> dict[str, Any]:
    """Get one version of the claim agent's configuration."""
    return request("GET", f"/versions/{version}")


def open_evaluation(
    run_id: str, version: int, settings: tuple[str, str], evaluation: dict[str, Any]
) -> dict[str, Any]:
    """Open a running evaluation of a version with a waiting copy of each of its
    set's claims: the model and reasoning effort in settings, and its N, set, tiny
    or not and round in evaluation."""
    model, effort = settings
    body = {"run_id": run_id, "version": version, "model": model}
    body |= {"reasoning_effort": effort}
    return request("POST", "/runs/evaluations", body | evaluation)


def run_heartbeat(run_id: str) -> dict[str, Any]:
    """Tell the app the agent is still at work on a running run."""
    return request("POST", f"/runs/{run_id}/heartbeat")


def stop_run(run_id: str, reason: str) -> dict[str, Any]:
    """Stop a run whose work ended, with why, if it's still running."""
    return request("POST", f"/runs/{run_id}/stop", {"reason": reason})


def get_run(run_id: str) -> dict[str, Any]:
    """Get a run with its claims, model cost, time and, once finished, summary."""
    return request("GET", f"/runs/{run_id}")


def list_claims_to_work(run_id: str) -> list[str]:
    """List the ids of the claims a run should work, oldest submitted first."""
    return request("GET", f"/runs/{run_id}/claims-to-work")


def record_run_claims(run_id: str, claim_ids: list[str]) -> dict[str, Any]:
    """Record the claims a running run works, in order."""
    return request("PUT", f"/runs/{run_id}/claims", {"claim_ids": claim_ids})


def finish_run(run_id: str) -> dict[str, Any]:
    """Finish a running run, with its summary."""
    return request("POST", f"/runs/{run_id}/finish")


def start_claim(claim_id: str, thread_id: str, run_id: str | None) -> dict[str, Any]:
    """Start the agent's work on a waiting claim, in a run or in none."""
    body = {"thread_id": thread_id, "run_id": run_id}
    return request("POST", f"/claims/{claim_id}/start", body)


def take_sent_back_claim(claim_id: str, run_id: str | None) -> dict[str, Any]:
    """Take a claim a handler sent back, for a run or, with none, for a resume;
    only the first caller gets it."""
    return request("POST", f"/claims/{claim_id}/take", {"run_id": run_id})


def resume_heartbeat(claim_id: str) -> dict[str, Any]:
    """Tell the app a resume of the claim is still at work."""
    return request("POST", f"/claims/{claim_id}/heartbeat")


def fail_claim(claim_id: str, error: str) -> dict[str, Any]:
    """Send a failed claim back to the queue, or to a handler when it fails twice."""
    return request("POST", f"/claims/{claim_id}/failure", {"error": error})


def record_step(claim_id: str, step: Step) -> dict[str, Any]:
    """Record one step of the agent's work on a claim."""
    return request("POST", f"/claims/{claim_id}/steps", step)


def record_decision(claim_id: str, decision: dict[str, Any]) -> dict[str, Any]:
    """Record the decision on a claim: decision, payout, section and reason."""
    return request("POST", f"/claims/{claim_id}/decision", decision)


def pay_claim(claim_id: str, amount: float) -> dict[str, Any]:
    """Pay the approved payout on a claim."""
    return request("POST", f"/claims/{claim_id}/payment", {"amount": amount})


def hold_for_sign_off(claim_id: str) -> dict[str, Any]:
    """Hold an approval whose payment the Gateway refused for a handler's
    sign-off."""
    return request("POST", f"/claims/{claim_id}/hold")


def record_model_call(claim_id: str, call: dict[str, Any]) -> dict[str, Any]:
    """Record one model call on a claim: its run, model, tokens and cost."""
    return request("POST", f"/claims/{claim_id}/model-calls", call)


def record_work_time(claim_id: str, stretch: dict[str, Any]) -> dict[str, Any]:
    """Record one stretch of work on a claim: its run, start and seconds."""
    return request("POST", f"/claims/{claim_id}/work-times", stretch)
