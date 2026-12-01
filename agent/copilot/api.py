"""The Copilot's API module: every path it takes to the app, as the handler it
helps. Each function takes the handler's sign-in first and sends it as a bearer
token; the Copilot never sends the agent's key. It has no path to one
evaluation, whose copies carry the handlers' decisions.

Each function returns the app's JSON. When the app refuses a request, it raises
httpx.HTTPStatusError with the app's message."""

from typing import Any
from urllib.parse import quote, urlencode

from agent import api


def call(sign_in: str, method: str, path: str, body: Any = None) -> Any:
    """Send a request to the app as the signed-in handler, and return its JSON."""
    return api.send(method, path, body, {"Authorization": f"Bearer {sign_in}"})


def one(segment: str) -> str:
    """An id as one path segment, with nothing in it read as a path, a query or a
    fragment, since the model gives most of them."""
    return quote(segment, safe="")


def get_signed_in_handler(sign_in: str) -> dict[str, Any]:
    """Get the signed-in handler and whether they can sign off over the limit."""
    return call(sign_in, "GET", "/handlers/me")


def get_conversation(sign_in: str, conversation_id: str) -> dict[str, Any]:
    """Get one of the handler's conversations with its turns, each as read."""
    return call(sign_in, "GET", f"/copilot/conversations/{one(conversation_id)}")


def list_claims(sign_in: str) -> list[dict[str, Any]]:
    """List the claims queue with each claim's status and decision."""
    return call(sign_in, "GET", "/claims")


def get_claim(sign_in: str, claim_id: str) -> dict[str, Any]:
    """Get one claim in full."""
    return call(sign_in, "GET", f"/claims/{one(claim_id)}")


def list_steps(sign_in: str, claim_id: str) -> list[dict[str, Any]]:
    """List the claim agent's steps on a claim."""
    return call(sign_in, "GET", f"/claims/{one(claim_id)}/steps")


def find_customers(sign_in: str, name: str) -> list[dict[str, Any]]:
    """Find the customers whose name holds any word of the name."""
    return call(sign_in, "GET", f"/customers?{urlencode({'name': name})}")


def get_customer(sign_in: str, customer_id: str) -> dict[str, Any]:
    """Get a customer with their policies, earlier claims and claims in the queue."""
    return call(sign_in, "GET", f"/customers/{one(customer_id)}")


def get_policy(sign_in: str, policy_id: str) -> dict[str, Any]:
    """Get one policy."""
    return call(sign_in, "GET", f"/policies/{one(policy_id)}")


def get_latest_dispatch(sign_in: str) -> dict[str, Any] | None:
    """Get the latest dispatch with its claims, or None."""
    return call(sign_in, "GET", "/dispatches/latest")


def list_evaluations(sign_in: str) -> list[dict[str, Any]]:
    """List the evaluations, newest first, each with its measures."""
    return call(sign_in, "GET", "/evaluations")


def get_settings(sign_in: str) -> dict[str, Any]:
    """Get the company's settings and their changes."""
    return call(sign_in, "GET", "/settings")


def count_payouts_over_limit(sign_in: str) -> dict[str, Any]:
    """Count the payouts over the approval limit, and those signed off by a handler."""
    return call(sign_in, "GET", "/payments/over-limit")


def get_run(sign_in: str, run_id: str) -> dict[str, Any]:
    """Get a dispatch or an evaluation with its status and, once finished, summary."""
    return call(sign_in, "GET", f"/runs/{one(run_id)}")


def start_dispatch(sign_in: str, n: int) -> dict[str, Any]:
    """Start a dispatch with n claim agents, and return its run's id."""
    return call(sign_in, "POST", "/dispatches", {"n": n})


def start_evaluation(sign_in: str, eval_set: str, tiny: bool, n: int) -> dict[str, Any]:
    """Start an evaluation of a set with n claim agents, and return its run's id."""
    body = {"eval_set": eval_set, "tiny": tiny, "n": n}
    return call(sign_in, "POST", "/evaluations", body)


def send_back_claim(sign_in: str, claim_id: str, note: str) -> dict[str, Any]:
    """Send a payout held for sign-off back to the agent with a note."""
    return call(sign_in, "POST", f"/claims/{one(claim_id)}/send-back", {"note": note})


def sign_off_claim(sign_in: str, claim_id: str) -> dict[str, Any]:
    """Sign off a payout held for sign-off, which pays it."""
    return call(sign_in, "POST", f"/claims/{one(claim_id)}/sign-off")


def pause_turn(
    sign_in: str, turn_id: int, claim_id: str, seconds: float
) -> dict[str, Any]:
    """Pause a turn on a confirmation for a claim held for a sign-off."""
    body = {"claim_id": claim_id, "seconds": seconds}
    return call(sign_in, "POST", f"/copilot/turns/{turn_id}/pause", body)


def record_step(sign_in: str, turn_id: int, step: dict[str, Any]) -> dict[str, Any]:
    """Record one step of the Copilot's work on a turn."""
    return call(sign_in, "POST", f"/copilot/turns/{turn_id}/steps", step)


def finish_turn(sign_in: str, turn_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """Finish a turn with its answer, model calls, cost and seconds."""
    return call(sign_in, "POST", f"/copilot/turns/{turn_id}/finish", body)


def fail_turn(sign_in: str, turn_id: int, error: str, seconds: float) -> dict[str, Any]:
    """Fail a turn with why and its seconds."""
    body = {"error": error, "seconds": seconds}
    return call(sign_in, "POST", f"/copilot/turns/{turn_id}/failure", body)
