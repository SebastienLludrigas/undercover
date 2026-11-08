"""The backend's one way to the agent's service: its address and `resume_claim`."""

import logging
import os

import httpx

logger = logging.getLogger(__name__)


def client() -> httpx.Client:
    """Return a client for the agent's service at UNDERCOVER_AGENT, or on port 8002."""
    return httpx.Client(
        base_url=os.getenv("UNDERCOVER_AGENT") or "http://127.0.0.1:8002"
    )


def resume_claim(claim_id: str) -> None:
    """Ask the agent's service to pick a claim back up after a sign-off. When it
    can't, the claim stays in progress for the agent's next run."""
    try:
        with client() as http:
            http.post(f"/claims/{claim_id}/resume").raise_for_status()
    except httpx.HTTPError as error:
        logger.warning("The agent's service didn't pick up %s: %s", claim_id, error)
