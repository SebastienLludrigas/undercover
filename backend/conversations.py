"""A signed-in handler's conversations with the UnderCover Copilot, each their own:
each message is a turn the app records, then hands to the Copilot with the
handler's sign-in, one turn at a time in a conversation. A message or an answer
begins its transaction by updating its conversation's row, which holds the row
until it commits, so two at once check one after the other."""

import uuid
from functools import partial
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy import Connection, insert, select, update

from backend import copilot_service
from backend.auth import SignedIn, SignIn
from backend.claims import find_claim
from backend.copilot_turns import as_read
from backend.db import DB, all_rows, first_row, now
from backend.invocations import hand_over
from backend.models import ConfirmationAnswer, CopilotMessage
from backend.tables import conversations, copilot_steps, copilot_turns

router = APIRouter(prefix="/api/copilot")

TITLE = 80
"""The most characters of the first question a conversation's title keeps."""

CHANGED = "The claim changed since the card was shown"


def not_found(conversation_id: str) -> HTTPException:
    return HTTPException(404, f"Conversation {conversation_id} not found")


def take_conversation(
    db: Connection, conversation_id: str, handler: dict[str, Any]
) -> None:
    """Update the handler's conversation's row, the transaction's first
    statement, or raise a 404."""
    touched = db.execute(
        update(conversations)
        .where(
            conversations.c.conversation_id == conversation_id,
            conversations.c.handler_id == handler["handler_id"],
        )
        .values(touched_at=now())
    )
    if touched.rowcount == 0:
        raise not_found(conversation_id)


def take_conversation_of(db: Connection, turn_id: int, handler: dict[str, Any]) -> str:
    """Update the row of the conversation the handler's turn is in, the
    transaction's first statement, and return its id, or raise a 404."""
    of_turn = (
        select(copilot_turns.c.conversation_id)
        .where(copilot_turns.c.turn_id == turn_id)
        .scalar_subquery()
    )
    touched = db.execute(
        update(conversations)
        .where(
            conversations.c.conversation_id == of_turn,
            conversations.c.handler_id == handler["handler_id"],
        )
        .values(touched_at=now())
        .returning(conversations.c.conversation_id)
    ).scalar()
    if touched is None:
        raise HTTPException(404, f"Turn {turn_id} not found")
    return touched


def add_turn(db: Connection, conversation_id: str, message: str) -> int:
    """Record a working turn for a message, and return its id."""
    started = now()
    turn = insert(copilot_turns).values(
        conversation_id=conversation_id,
        message=message,
        status="working",
        started_at=started,
        working_since=started,
    )
    return db.execute(turn.returning(copilot_turns.c.turn_id)).scalar_one()


def refuse_while_busy(db: Connection, conversation_id: str) -> None:
    """Raise a 409 while the conversation's latest turn works or waits."""
    latest = first_row(
        db,
        select(copilot_turns)
        .where(copilot_turns.c.conversation_id == conversation_id)
        .order_by(copilot_turns.c.turn_id.desc())
        .limit(1),
    )
    status = as_read(latest)["status"] if latest else None
    if status == "working":
        raise HTTPException(409, "The Copilot is still working on your last message")
    if status == "waiting":
        raise HTTPException(409, "Answer the confirmation first")


def fail_untaken(db: Connection, turn_id: int, reason: str) -> None:
    """Fail a turn the Copilot didn't take, with the handler's answer."""
    db.execute(
        update(copilot_turns)
        .where(copilot_turns.c.turn_id == turn_id)
        .values(status="failed", error=reason, finished_at=now())
    )


def hand_turn_over(
    db: Connection, conversation_id: str, turn_id: int, message: str, sign_in: str
) -> dict[str, Any]:
    """Hand a committed turn to the Copilot, failing it if it isn't taken."""
    hand_over(
        db,
        partial(copilot_service.take_turn, conversation_id, turn_id, message, sign_in),
        partial(fail_untaken, db, turn_id),
    )
    return {"conversation_id": conversation_id, "turn_id": turn_id}


@router.get("/conversations", operation_id="list_conversations")
def list_conversations(handler: SignedIn, db: DB) -> list[dict[str, Any]]:
    """List the signed-in handler's conversations, newest started first."""
    query = (
        select(
            conversations.c.conversation_id,
            conversations.c.title,
            conversations.c.started_at,
        )
        .where(conversations.c.handler_id == handler["handler_id"])
        .order_by(conversations.c.conversation_no.desc())
    )
    return all_rows(db, query)


@router.get("/conversations/{conversation_id}", operation_id="get_conversation")
def get_conversation(conversation_id: str, handler: SignedIn, db: DB) -> dict[str, Any]:
    """Get one of the handler's conversations, its turns and their steps in order."""
    found = first_row(
        db,
        select(conversations).where(
            conversations.c.conversation_id == conversation_id,
            conversations.c.handler_id == handler["handler_id"],
        ),
    )
    if found is None:
        raise not_found(conversation_id)
    turns = all_rows(
        db,
        select(copilot_turns)
        .where(copilot_turns.c.conversation_id == conversation_id)
        .order_by(copilot_turns.c.turn_id),
    )
    steps = all_rows(
        db,
        select(copilot_steps)
        .join(copilot_turns)
        .where(copilot_turns.c.conversation_id == conversation_id)
        .order_by(copilot_steps.c.step_id),
    )
    return {
        "conversation_id": conversation_id,
        "title": found["title"],
        "started_at": found["started_at"],
        "turns": [
            as_read(turn)
            | {"steps": [step for step in steps if step["turn_id"] == turn["turn_id"]]}
            for turn in turns
        ],
    }


@router.post("/conversations", operation_id="start_conversation", status_code=202)
def start_conversation(
    body: CopilotMessage, handler: SignedIn, sign_in: SignIn, db: DB
) -> dict[str, Any]:
    """Start a conversation with a first message, and hand its turn to the Copilot."""
    conversation_id = str(uuid.uuid4())
    with db.begin():
        started = now()
        db.execute(
            insert(conversations).values(
                conversation_id=conversation_id,
                handler_id=handler["handler_id"],
                title=body.message[:TITLE],
                started_at=started,
                touched_at=started,
            )
        )
        turn_id = add_turn(db, conversation_id, body.message)
    return hand_turn_over(db, conversation_id, turn_id, body.message, sign_in)


@router.post(
    "/conversations/{conversation_id}/turns",
    operation_id="send_message",
    status_code=202,
)
def send_message(
    conversation_id: str,
    body: CopilotMessage,
    handler: SignedIn,
    sign_in: SignIn,
    db: DB,
) -> dict[str, Any]:
    """Send a message in a conversation once its last turn has ended."""
    with db.begin():
        take_conversation(db, conversation_id, handler)
        refuse_while_busy(db, conversation_id)
        turn_id = add_turn(db, conversation_id, body.message)
    return hand_turn_over(db, conversation_id, turn_id, body.message, sign_in)


def claim_changed(db: Connection, card: dict[str, Any]) -> bool:
    """Whether the card's claim no longer waits for a sign-off with the card's
    decision, by its time, payout and reason."""
    claim = find_claim(db, card["claim_id"])
    if claim["status"] != "waiting_for_sign_off":
        return True
    decision = claim["decision"]
    return any(decision[key] != card[key] for key in ("decided_at", "payout", "reason"))


def put_card_back(db: Connection, turn_id: int, _: str) -> None:
    """Put a turn whose answer the Copilot didn't take back to waiting."""
    db.execute(
        update(copilot_turns)
        .where(copilot_turns.c.turn_id == turn_id)
        .values(status="waiting", confirmation_answer=None, canceled_because=None)
    )


@router.post(
    "/turns/{turn_id}/answer", operation_id="answer_confirmation", status_code=202
)
def answer_confirmation(
    turn_id: int,
    body: ConfirmationAnswer,
    handler: SignedIn,
    sign_in: SignIn,
    db: DB,
) -> dict[str, Any]:
    """Answer a turn's confirmation, sign_off or cancel, and carry the turn on."""
    with db.begin():
        conversation_id = take_conversation_of(db, turn_id, handler)
        turn = first_row(
            db, select(copilot_turns).where(copilot_turns.c.turn_id == turn_id)
        )
        if turn is None or turn["status"] != "waiting":
            raise HTTPException(409, f"Turn {turn_id} isn't waiting for a confirmation")
        changed = body.answer == "sign_off" and claim_changed(db, turn["confirmation"])
        answer = "cancel" if changed else body.answer
        db.execute(
            update(copilot_turns)
            .where(copilot_turns.c.turn_id == turn_id)
            .values(
                status="working",
                working_since=now(),
                confirmation_answer=answer,
                canceled_because=CHANGED if changed else None,
            )
        )
    hand_over(
        db,
        partial(
            copilot_service.carry_on, conversation_id, turn_id, answer, changed, sign_in
        ),
        partial(put_card_back, db, turn_id),
    )
    return {"turn_id": turn_id, "answer": answer, "changed": changed}
