"""A senior handler's review of an approval held for a sign-off."""

from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy import update

from backend import agent_service
from backend.auth import Approver
from backend.claims import find_claim
from backend.db import DB, now
from backend.tables import decisions
from backend.workflow import move_claim, record_payment

router = APIRouter(prefix="/api/claims/{claim_id}")


def require_original(claim: dict[str, Any]) -> None:
    """Raise a 409 for an evaluation's copy, which nobody signs off."""
    if claim["copy_of"]:
        raise HTTPException(
            409,
            f"Claim {claim['claim_id']} is a copy for an evaluation, which nobody "
            "signs off",
        )


@router.post("/sign-off", operation_id="sign_off_claim")
def sign_off_claim(claim_id: str, handler: Approver, db: DB) -> dict[str, Any]:
    """Sign off a held payout as the signed-in handler, which pays it."""
    with db.begin():
        require_original(find_claim(db, claim_id))
        move_claim(db, claim_id, "waiting_for_sign_off", status="decided")
        db.execute(
            update(decisions)
            .where(decisions.c.claim_id == claim_id)
            .values(signed_off_by=handler["name"], signed_off_at=now())
        )
        record_payment(db, find_claim(db, claim_id))
    agent_service.resume_claim(claim_id)
    return find_claim(db, claim_id)
