"""The improver's proposals: a new version of the claim agent's configuration or of
its recipe. Nothing a proposal holds takes effect until a handler approves it, and
the approval makes the new version."""

from functools import partial
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, delete, func, insert, select, update

from backend import agent_service
from backend.agent_work import take_turn
from backend.auth import Approver, agent_key
from backend.db import DB, first_row, now
from backend.invocations import hand_over
from backend.models import Proposal, ProposalDecision
from backend.recipes import newest_recipe
from backend.round_state import find_round, move, require_open
from backend.tables import configuration_versions, proposals, recipe_versions
from backend.versions import current_version

router = APIRouter(prefix="/api")

IMPROVER = "The improver"


def find_proposal(db: Connection, round_id: str, proposal_id: int) -> dict[str, Any]:
    """Return a round's proposal, or raise a 404."""
    found = first_row(
        db,
        select(proposals).where(
            proposals.c.round_id == round_id, proposals.c.proposal_id == proposal_id
        ),
    )
    if found is None:
        raise HTTPException(404, f"Proposal {proposal_id} not found")
    return found


def next_number(db: Connection, column: Any) -> int:
    """The number after the highest in a version column."""
    return db.execute(select(func.max(column))).scalar_one() + 1


def make(db: Connection, proposal: dict[str, Any], approved: dict[str, Any]) -> int:
    """Make the version an approved proposal holds, a configuration version to try
    in its round or the newest recipe, and return its number."""
    made = {
        "reason": proposal["reason"],
        "proposed_by": IMPROVER,
        "round_id": proposal["round_id"],
        **approved,
    }
    if proposal["kind"] == "recipe":
        number = next_number(db, recipe_versions.c.version)
        db.execute(
            insert(recipe_versions).values(
                version=number, recipe=proposal["content"]["recipe"], **made
            )
        )
        return number
    number = next_number(db, configuration_versions.c.version)
    db.execute(
        insert(configuration_versions).values(
            version=number,
            **proposal["content"],
            **made,
            based_on=proposal["based_on"],
            status="trying",
        )
    )
    move(db, proposal["round_id"], version=number, reason=proposal["reason"])
    return number


def record_review(
    db: Connection,
    round_id: str,
    proposal_id: int,
    body: ProposalDecision,
    handler: str,
) -> int | None:
    """Record a handler's review of a waiting proposal and move its round on, as
    heard from now. An approval makes its version, whose number it returns."""
    require_open(find_round(db, round_id))
    proposal = find_proposal(db, round_id, proposal_id)
    if proposal["status"] != "waiting":
        raise HTTPException(409, f"Proposal {proposal_id} is {proposal['status']}")
    approve = body.decision == "approve"
    decided = {"decided_by": handler, "decided_at": now()}
    db.execute(
        update(proposals)
        .where(proposals.c.proposal_id == proposal_id)
        .values(
            status="approved" if approve else "rejected",
            rejection=None if approve else body.reason,
            **decided,
        )
    )
    made = None
    if approve:
        approved = {"approved_by": handler, "approved_at": decided["decided_at"]}
        made = make(db, proposal, approved)
    move(db, round_id, stage="improving", heard_at=decided["decided_at"])
    return made


def clear_review(
    db: Connection, round_id: str, proposal_id: int, made: int | None
) -> None:
    """Undo a review: delete the version it made, which nothing has used yet, and
    put the proposal and its round back to waiting for a handler."""
    proposal = find_proposal(db, round_id, proposal_id)
    kind = proposal["kind"]
    if made is not None:
        table = recipe_versions if kind == "recipe" else configuration_versions
        db.execute(delete(table).where(table.c.version == made))
    db.execute(
        update(proposals)
        .where(proposals.c.proposal_id == proposal_id)
        .values(status="waiting", rejection=None, decided_by=None, decided_at=None)
    )
    tried = {"version": None, "reason": None} if kind == "change" else {}
    move(db, round_id, stage=f"waiting_for_{kind}", **tried)


@router.post(
    "/rounds/{round_id}/proposals/{proposal_id}/decision",
    operation_id="decide_proposal",
    status_code=202,
)
def decide_proposal(
    round_id: str,
    proposal_id: int,
    body: ProposalDecision,
    handler: Approver,
    db: DB,
) -> dict[str, str]:
    """Record a handler's review of a proposal, and hand the round to the agent."""
    with db.begin():
        take_turn(db)
        made = record_review(db, round_id, proposal_id, body, handler["name"])

    def undo(_: str) -> None:
        clear_review(db, round_id, proposal_id, made)

    hand_over(db, partial(agent_service.carry_round_on, round_id, proposal_id), undo)
    return {"round_id": round_id}


@router.post(
    "/improver/rounds/{round_id}/proposals",
    operation_id="record_proposal",
    dependencies=[Depends(agent_key)],
)
def record_proposal(round_id: str, body: Proposal, db: DB) -> dict[str, Any]:
    """Record a proposal the improver waits on, until a handler decides on it."""
    with db.begin():
        found = find_round(db, round_id)
        require_open(found)
        if body.kind == "change" and found["version"] is not None:
            tries = (
                f"Round {found['round_no']} already tries version {found['version']}"
            )
            raise HTTPException(409, f"{tries}, and a round tries only one")
        based_on = (
            current_version(db) if body.kind == "change" else newest_recipe(db)
        )["version"]
        query = insert(proposals).values(
            round_id=round_id,
            kind=body.kind,
            content=body.content.model_dump(),
            reason=body.reason,
            based_on=based_on,
            status="waiting",
        )
        made = dict(db.execute(query.returning(*proposals.c)).mappings().one())
        move(db, round_id, stage=f"waiting_for_{body.kind}")
    return made
