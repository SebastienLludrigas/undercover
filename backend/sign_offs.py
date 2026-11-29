"""A senior handler's review of an approval held for a sign-off: a sign-off, which
pays it, or a send back with a note, which the agent takes up to decide again."""

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, delete, insert, update

from backend import agent_service
from backend.auth import Approver, agent_key
from backend.claims import find_claim
from backend.db import DB, now
from backend.models import SendBack, TakeClaim
from backend.tables import decisions, payout_calculations, sent_back_decisions
from backend.workflow import add_step, change_claim, move_claim, record_payment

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


def keep_sent_back(db: Connection, claim: dict[str, Any], note: str, by: str) -> None:
    """Keep the decision sent back with its note, who and when, then clear it and
    the calculation on file for the attempt, so a new approval needs its own."""
    claim_id = claim["claim_id"]
    kept = {
        key: value
        for key, value in claim["decision"].items()
        if key not in ("signed_off_by", "signed_off_at")
    }
    db.execute(
        insert(sent_back_decisions).values(
            claim_id=claim_id, **kept, note=note, sent_back_by=by, sent_back_at=now()
        )
    )
    db.execute(delete(decisions).where(decisions.c.claim_id == claim_id))
    db.execute(
        delete(payout_calculations).where(
            payout_calculations.c.claim_id == claim_id,
            payout_calculations.c.attempt == claim["attempts"],
        )
    )


@router.post("/send-back", operation_id="send_back_claim")
def send_back_claim(
    claim_id: str, body: SendBack, handler: Approver, db: DB
) -> dict[str, Any]:
    """Send a held approval back to the agent to decide again, with a note."""
    with db.begin():
        require_original(find_claim(db, claim_id))
        move_claim(db, claim_id, "waiting_for_sign_off", status="sent_back")
        keep_sent_back(db, find_claim(db, claim_id), body.note, handler["name"])
        said = {"note": body.note, "by": handler["name"]}
        add_step(db, claim_id, "sent_back", json.dumps(said))
    agent_service.resume_claim(claim_id)
    return find_claim(db, claim_id)


@router.post(
    "/take",
    operation_id="take_sent_back_claim",
    dependencies=[Depends(agent_key)],
)
def take_sent_back_claim(claim_id: str, body: TakeClaim, db: DB) -> dict[str, Any]:
    """Take a sent-back claim for a run or a resume; only the first caller gets it."""
    heard_at = now() if body.run_id is None else None
    with db.begin():
        move_claim(
            db,
            claim_id,
            "sent_back",
            status="in_progress",
            run_id=body.run_id,
            resume_heard_at=heard_at,
        )
    return find_claim(db, claim_id)


@router.post(
    "/heartbeat", operation_id="resume_heartbeat", dependencies=[Depends(agent_key)]
)
def resume_heartbeat(claim_id: str, db: DB) -> dict[str, Any]:
    """Hear that the agent's resume of a claim is still at work."""
    with db.begin():
        find_claim(db, claim_id)
        change_claim(db, claim_id, resume_heard_at=now())
    return find_claim(db, claim_id)
