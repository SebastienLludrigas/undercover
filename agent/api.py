"""The backend's API, the agent's only way to the claims, runs and instructions.

Each function calls one backend operation and returns its JSON. When the backend
refuses a request, it raises httpx.HTTPStatusError with the backend's message.
"""

from typing import Any, Literal, TypedDict

import httpx

BACKEND_URL = "http://localhost:8000"

Document = Literal["policy_wording", "claims_manual"]


class Todo(TypedDict):
    content: str
    status: Literal["to_do", "in_progress", "done", "left_for_handler"]


def client() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def request(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Send a request to the backend's API and return its JSON."""
    with client() as http:
        response = http.request(method, f"/api{path}", json=body)
    return response.raise_for_status().json()


def list_claims() -> list[dict[str, Any]]:
    """List the claims queue in id order, with each claim's status and decision."""
    return request("GET", "/claims")


def get_claim(claim_id: str) -> dict[str, Any]:
    """Get one claim in full, with its status, decision and payment."""
    return request("GET", f"/claims/{claim_id}")


def get_policy(policy_id: str) -> dict[str, Any]:
    """Get one policy."""
    return request("GET", f"/policies/{policy_id}")


def get_claim_history(customer_id: str) -> dict[str, Any]:
    """Get a customer's earlier claims."""
    return request("GET", f"/customers/{customer_id}/claims")


def list_sections(document: Document) -> list[dict[str, Any]]:
    """List a document's sections, each with its number and title."""
    return request("GET", f"/documents/{document}/sections")


def read_section(document: Document, number: int) -> dict[str, Any]:
    """Read one section of a document."""
    return request("GET", f"/documents/{document}/sections/{number}")


def get_instructions() -> dict[str, str]:
    """Get the agent's instructions: `queue` and `claim`."""
    return request("GET", "/instructions")


def start_run(run_id: str, cap: int) -> dict[str, Any]:
    """Open a run capped at a number of claims."""
    return request("POST", "/runs", {"run_id": run_id, "cap": cap})


def get_run(run_id: str) -> dict[str, Any]:
    """Get a run with its cap, to-do list and the claims it should still work."""
    return request("GET", f"/runs/{run_id}")


def update_todos(run_id: str, todos: list[Todo]) -> dict[str, Any]:
    """Replace a run's to-do list."""
    return request("PUT", f"/runs/{run_id}/todos", {"todos": todos})


def finish_run(run_id: str, summary: str) -> dict[str, Any]:
    """Record a run's summary and the time it finished."""
    return request("POST", f"/runs/{run_id}/finish", {"summary": summary})


def start_claim(claim_id: str, thread_id: str, run_id: str) -> dict[str, Any]:
    """Start the agent's work on a waiting claim, within the run's cap."""
    body = {"thread_id": thread_id, "run_id": run_id}
    return request("POST", f"/claims/{claim_id}/start", body)


def fail_claim(claim_id: str, error: str) -> dict[str, Any]:
    """Send a failed claim back to the queue, or to a handler when it fails twice."""
    return request("POST", f"/claims/{claim_id}/failure", {"error": error})


def record_step(claim_id: str, step: dict[str, str]) -> dict[str, Any]:
    """Record one step of the agent's work on a claim."""
    return request("POST", f"/claims/{claim_id}/steps", step)


def record_decision(claim_id: str, decision: dict[str, Any]) -> dict[str, Any]:
    """Record the decision on a claim: decision, payout, section and reason."""
    return request("POST", f"/claims/{claim_id}/decision", decision)


def pay_claim(claim_id: str, amount: float) -> dict[str, Any]:
    """Pay the approved payout on a claim."""
    return request("POST", f"/claims/{claim_id}/payment", {"amount": amount})
