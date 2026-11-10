"""The UnderCover Agent's service, its entry point beside the command line: it
picks a claim back up after a handler's sign-off. Its lines go to uvicorn's log."""

import logging

from fastapi import BackgroundTasks, FastAPI, HTTPException

from agent import api, claim

logger = logging.getLogger("uvicorn.error")

app = FastAPI(title="UnderCover Agent")

resuming: set[str] = set()
"""The claims the service is carrying on after a sign-off, which a dispatch
skips."""


def carry_on(claim_id: str) -> None:
    """Carry the claim on in no run, log its line, and stop counting it as being
    resumed."""
    try:
        logger.info(claim.work(claim_id, None))
    finally:
        resuming.discard(claim_id)


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, background: BackgroundTasks) -> None:
    """Pick a claim back up after a handler's sign-off."""
    status = api.get_claim(claim_id)["status"]
    if status != "in_progress":
        raise HTTPException(409, f"Claim {claim_id} is {status}, not in_progress")
    resuming.add(claim_id)
    background.add_task(carry_on, claim_id)
