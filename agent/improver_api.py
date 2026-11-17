"""The improver's paths to the backend: its rounds, what it reads of the results,
its proposals and its verdicts. The claim agent's `api.py` has none of them, so
it has no way to the scores or the handlers' decisions."""

from typing import Any

from agent.api import request


def open_round(body: dict[str, Any]) -> dict[str, Any]:
    """Open a round with its id, thread id and who started it."""
    return request("POST", "/improver/rounds", body)


def get_round(round_id: str) -> dict[str, Any]:
    """Get a round with its stage, settings, recipe and proposals."""
    return request("GET", f"/improver/rounds/{round_id}")


def get_results(round_id: str) -> dict[str, Any]:
    """Get what the improver reads of the current version, the rule and its limits."""
    return request("GET", f"/improver/rounds/{round_id}/results")


def get_current_recipe() -> dict[str, Any]:
    """Get the newest version of the improver's recipe."""
    return request("GET", "/improver/recipes/current")


def record_proposal(round_id: str, proposal: dict[str, Any]) -> dict[str, Any]:
    """Record a proposal the improver waits on."""
    return request("POST", f"/improver/rounds/{round_id}/proposals", proposal)


def record_proposal_decision(
    round_id: str, proposal_id: int, decision: dict[str, Any]
) -> dict[str, Any]:
    """Record a handler's decision on a proposal."""
    path = f"/improver/rounds/{round_id}/proposals/{proposal_id}/decision"
    return request("POST", path, decision)


def record_improver_call(round_id: str, call: dict[str, Any]) -> dict[str, Any]:
    """Record one of the improver's model calls: its model, tokens and cost."""
    return request("POST", f"/improver/rounds/{round_id}/model-calls", call)


def record_verdict(round_id: str) -> dict[str, Any]:
    """Keep or roll back the version the round tried, and return the round."""
    return request("POST", f"/improver/rounds/{round_id}/verdict")


def finish_round(round_id: str) -> dict[str, Any]:
    """Finish the round once the improver has finished its work."""
    return request("POST", f"/improver/rounds/{round_id}/finish")


def stop_working_round(round_id: str) -> dict[str, Any]:
    """Stop the round if its stretch of work left it working, with its run."""
    return request("POST", f"/improver/rounds/{round_id}/stop")
