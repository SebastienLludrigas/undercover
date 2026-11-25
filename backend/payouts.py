"""The payout operation: UnderCover's payout rules applied to a claim under its
policy, with the latest calculation kept for each attempt at the claim."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import Connection, delete, insert, select

from backend.auth import agent_key
from backend.claims import find_claim, find_policy
from backend.db import DB, first_row, now, setting
from backend.models import PayoutRequest
from backend.payout_rules import Payout, work_out_payout
from backend.tables import payout_calculations

router = APIRouter(prefix="/api", dependencies=[Depends(agent_key)])


def find_calculation(db: Connection, claim: dict[str, Any]) -> dict[str, Any] | None:
    """Return the latest calculation for the claim's current attempt, if any."""
    query = select(payout_calculations).where(
        payout_calculations.c.claim_id == claim["claim_id"],
        payout_calculations.c.attempt == claim["attempts"],
    )
    return first_row(db, query)


def keep_calculation(db: Connection, claim: dict[str, Any], payout: Payout) -> None:
    """Keep a calculation as the latest for the claim's current attempt."""
    key = {"claim_id": claim["claim_id"], "attempt": claim["attempts"]}
    db.execute(
        delete(payout_calculations).where(
            payout_calculations.c.claim_id == key["claim_id"],
            payout_calculations.c.attempt == key["attempt"],
        )
    )
    db.execute(
        insert(payout_calculations).values(
            **key,
            calculation=payout["calculation"],
            payout=payout["payout"],
            calculated_at=now(),
        )
    )


@router.post("/claims/{claim_id}/payout", operation_id="calculate_payout")
def calculate_payout(claim_id: str, body: PayoutRequest, db: DB) -> Payout:
    """Work out a claim's payout under its policy, kept for its current attempt."""
    with db.begin():
        claim = find_claim(db, claim_id)
        payout = work_out_payout(
            find_policy(db, claim["policy_id"]),
            setting(db, "plans"),
            setting(db, "payout_approval_limit"),
            body,
        )
        keep_calculation(db, claim, payout)
    return payout
