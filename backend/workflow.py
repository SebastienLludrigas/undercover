"""Write operations: the agent's work on a claim, its failures, decision, payment
and sign-off."""

import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.claims import find_claim
from backend.db import DB, now, setting
from backend.models import Decision, Failure, Payment, SignOff, StartClaim, Step
from backend.runs import find_run, started

router = APIRouter(prefix="/api/claims/{claim_id}")

MAX_ATTEMPTS = 2


def require_status(claim: dict[str, Any], status: str) -> None:
    """Raise a 409 unless the claim is in the given status."""
    if claim["status"] != status:
        raise HTTPException(
            409, f"Claim {claim['claim_id']} is {claim['status']}, not {status}"
        )


def money(amount: float) -> str:
    """Format an amount in US dollars, such as $1,250.00."""
    return f"${amount:,.2f}"


def set_status(db: sqlite3.Connection, claim_id: str, status: str) -> None:
    """Move a claim to a new status."""
    db.execute("UPDATE claims SET status = ? WHERE claim_id = ?", (status, claim_id))


def add_step(
    db: sqlite3.Connection, claim_id: str, kind: str, content: str
) -> dict[str, Any]:
    """Add a step to a claim and return it."""
    cursor = db.execute(
        "INSERT INTO steps (claim_id, kind, content, created_at) "
        "VALUES (?, ?, ?, ?) RETURNING *",
        (claim_id, kind, content, now()),
    )
    return dict(cursor.fetchone())


def require_room(db: sqlite3.Connection, run_id: str) -> None:
    """Raise a 409 when the run has already started as many claims as its cap."""
    cap = find_run(db, run_id)["cap"]
    if started(db, run_id) >= cap:
        raise HTTPException(409, f"Run {run_id} has reached its cap of {cap} claims")


@router.post("/start", operation_id="start_claim")
def start_claim(claim_id: str, body: StartClaim, db: DB) -> dict[str, Any]:
    """Start the agent's work on a waiting claim, within the run's cap."""
    find_run(db, body.run_id)
    with db:
        db.execute("BEGIN IMMEDIATE")
        claim = find_claim(db, claim_id)
        require_status(claim, "waiting")
        if claim["run_id"] != body.run_id:
            require_room(db, body.run_id)
        db.execute(
            "UPDATE claims SET status = 'in_progress', thread_id = ?, run_id = ? "
            "WHERE claim_id = ?",
            (body.thread_id, body.run_id, claim_id),
        )
    return find_claim(db, claim_id)


@router.post("/failure", operation_id="fail_claim")
def fail_claim(claim_id: str, body: Failure, db: DB) -> dict[str, Any]:
    """Send a failed claim back to the queue, or to a handler when it fails twice."""
    claim = find_claim(db, claim_id)
    require_status(claim, "in_progress")
    attempts = claim["attempts"] + 1
    status = "left_for_handler" if attempts >= MAX_ATTEMPTS else "waiting"
    with db:
        add_step(db, claim_id, "error", body.error)
        db.execute(
            "UPDATE claims SET status = ?, attempts = ? WHERE claim_id = ?",
            (status, attempts, claim_id),
        )
    return find_claim(db, claim_id)


@router.post("/steps", operation_id="record_step")
def record_step(claim_id: str, body: Step, db: DB) -> dict[str, Any]:
    """Record one step of the agent's work on a claim."""
    find_claim(db, claim_id)
    with db:
        return add_step(db, claim_id, body.kind, body.content)


@router.get("/steps", operation_id="list_steps")
def list_steps(claim_id: str, db: DB) -> list[dict[str, Any]]:
    """List the steps of the agent's work on a claim, in order."""
    find_claim(db, claim_id)
    rows = db.execute(
        "SELECT * FROM steps WHERE claim_id = ? ORDER BY step_id", (claim_id,)
    )
    return [dict(row) for row in rows]


@router.post("/decision", operation_id="record_decision")
def record_decision(claim_id: str, body: Decision, db: DB) -> dict[str, Any]:
    """Record the decision on a claim in progress; a payout over the limit is held."""
    require_status(find_claim(db, claim_id), "in_progress")
    held = body.decision == "approve" and body.payout > setting(
        db, "payout_approval_limit"
    )
    with db:
        db.execute(
            "INSERT INTO decisions VALUES (?, ?, ?, ?, ?, ?)",
            (claim_id, body.decision, body.payout, body.section, body.reason, now()),
        )
        set_status(db, claim_id, "waiting_for_sign_off" if held else "decided")
    return find_claim(db, claim_id)


@router.post("/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, body: Payment, db: DB) -> dict[str, Any]:
    """Pay the approved payout on a claim; a payout over the limit needs a sign-off."""
    claim = find_claim(db, claim_id)
    decision = claim["decision"]
    if decision is None or decision["decision"] != "approve":
        raise HTTPException(409, f"Claim {claim_id} is not approved")
    if claim["payment"]:
        raise HTTPException(409, f"Claim {claim_id} is already paid")
    limit = setting(db, "payout_approval_limit")
    if decision["payout"] > limit:
        raise HTTPException(
            403, f"A payout over {money(limit)} needs a handler's sign-off"
        )
    if round(body.amount, 2) != round(decision["payout"], 2):
        raise HTTPException(
            422,
            f"The amount must be the approved payout of {money(decision['payout'])}",
        )
    with db:
        db.execute(
            "INSERT INTO payments VALUES (?, ?, ?, NULL)",
            (claim_id, decision["payout"], now()),
        )
    return find_claim(db, claim_id)


@router.post("/sign-off", operation_id="sign_off_claim")
def sign_off_claim(claim_id: str, body: SignOff, db: DB) -> dict[str, Any]:
    """Sign off a held payout as a handler, which pays it and decides the claim."""
    claim = find_claim(db, claim_id)
    require_status(claim, "waiting_for_sign_off")
    handler = db.execute(
        "SELECT * FROM handlers WHERE handler_id = ?", (body.handler_id,)
    ).fetchone()
    if handler is None:
        raise HTTPException(404, f"Handler {body.handler_id} not found")
    if not handler["can_approve_over_limit"]:
        raise HTTPException(
            403, f"{handler['name']} can't sign off payouts over the limit"
        )
    with db:
        db.execute(
            "INSERT INTO payments VALUES (?, ?, ?, ?)",
            (claim_id, claim["decision"]["payout"], now(), handler["name"]),
        )
        set_status(db, claim_id, "decided")
    return find_claim(db, claim_id)
