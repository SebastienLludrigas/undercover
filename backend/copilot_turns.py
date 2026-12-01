"""What the Copilot records on a handler's turn, with the handler's sign-in: its
steps, a pause for a confirmation, which the app fills in from our records, and
the turn's finish or failure. Each needs a turn of the handler's own that reads
as working: one working for more than 20 minutes reads as stopped. Nothing here
pays or decides."""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy import Connection, func, insert, select, update

from backend.auth import SignedIn
from backend.claims import find_claim
from backend.db import DB, first_row, now
from backend.models import CopilotStep, Pause, TurnFailure, TurnFinish
from backend.sign_offs import require_original
from backend.tables import conversations, copilot_steps, copilot_turns, customers
from backend.workflow import require_status

router = APIRouter(prefix="/api/copilot/turns/{turn_id}")

STOPS_AFTER = timedelta(minutes=20)
"""How long a turn works before it reads as stopped."""


def stopped_before() -> str:
    """The time before which a working turn's start reads as stopped."""
    return (datetime.now(UTC) - STOPS_AFTER).isoformat(timespec="seconds")


def as_read(turn: dict[str, Any]) -> dict[str, Any]:
    """The turn with its status as read: a working turn reads as stopped once it
    has worked for more than 20 minutes."""
    if turn["status"] == "working" and turn["working_since"] < stopped_before():
        return turn | {"status": "stopped"}
    return turn


def find_turn(db: Connection, turn_id: int, handler: dict[str, Any]) -> dict[str, Any]:
    """Return a turn of the handler's own as read, or raise a 404."""
    query = (
        select(copilot_turns)
        .join(conversations)
        .where(
            copilot_turns.c.turn_id == turn_id,
            conversations.c.handler_id == handler["handler_id"],
        )
    )
    turn = first_row(db, query)
    if turn is None:
        raise HTTPException(404, f"Turn {turn_id} not found")
    return as_read(turn)


def working_turn(
    db: Connection, turn_id: int, handler: dict[str, Any]
) -> dict[str, Any]:
    """Return a turn of the handler's own that reads as working, or raise a 404
    or a 409."""
    turn = find_turn(db, turn_id, handler)
    if turn["status"] != "working":
        raise HTTPException(409, f"Turn {turn_id} is {turn['status']}, not working")
    return turn


def end_turn(db: Connection, turn_id: int, seconds: float, **values: Any) -> None:
    """Move a working turn on, adding the Copilot's working seconds."""
    db.execute(
        update(copilot_turns)
        .where(copilot_turns.c.turn_id == turn_id)
        .values(seconds=copilot_turns.c.seconds + seconds, **values)
    )


def confirmation_card(db: Connection, claim_id: str) -> dict[str, Any]:
    """The card for a claim held for a sign-off, from our records, with the held
    decision's time, or raise a 409 for a copy or a claim not held."""
    claim = find_claim(db, claim_id)
    require_original(claim)
    require_status(claim, "waiting_for_sign_off")
    decision = claim["decision"]
    customer = select(customers.c.name).where(
        customers.c.customer_id == claim["customer_id"]
    )
    return {
        "claim_id": claim_id,
        "customer_name": db.scalar(customer),
        "payout": decision["payout"],
        "reason": decision["reason"],
        "decided_at": decision["decided_at"],
    }


@router.post("/steps", operation_id="record_copilot_step")
def record_copilot_step(
    turn_id: int, body: CopilotStep, handler: SignedIn, db: DB
) -> dict[str, Any]:
    """Record a tool call or its result, a step of the Copilot's work on a turn."""
    with db.begin():
        working_turn(db, turn_id, handler)
        step = insert(copilot_steps).values(
            turn_id=turn_id, **body.model_dump(), created_at=now()
        )
        step_id = db.execute(step.returning(copilot_steps.c.step_id)).scalar_one()
    return {"step_id": step_id}


@router.post("/pause", operation_id="pause_turn")
def pause_turn(turn_id: int, body: Pause, handler: SignedIn, db: DB) -> dict[str, Any]:
    """Pause a working turn on a confirmation card for a claim held for a sign-off."""
    with db.begin():
        working_turn(db, turn_id, handler)
        last = select(func.max(copilot_steps.c.step_id)).where(
            copilot_steps.c.turn_id == turn_id
        )
        card = confirmation_card(db, body.claim_id) | {
            "after_step": db.scalar(last) or 0
        }
        end_turn(db, turn_id, body.seconds, status="waiting", confirmation=card)
        return find_turn(db, turn_id, handler)


@router.post("/finish", operation_id="finish_turn")
def finish_turn(
    turn_id: int, body: TurnFinish, handler: SignedIn, db: DB
) -> dict[str, Any]:
    """Finish a working turn with the Copilot's answer, model calls, cost and time."""
    with db.begin():
        working_turn(db, turn_id, handler)
        end_turn(
            db,
            turn_id,
            body.seconds,
            status="done",
            answer=body.answer,
            model_calls=body.model_calls,
            cost=body.cost,
            finished_at=now(),
        )
        return find_turn(db, turn_id, handler)


@router.post("/failure", operation_id="fail_turn")
def fail_turn(
    turn_id: int, body: TurnFailure, handler: SignedIn, db: DB
) -> dict[str, Any]:
    """Fail a working turn with the Copilot's error and time."""
    with db.begin():
        working_turn(db, turn_id, handler)
        end_turn(
            db,
            turn_id,
            body.seconds,
            status="failed",
            error=body.error,
            finished_at=now(),
        )
        return find_turn(db, turn_id, handler)
