"""The improver's proposals: a new version of the claim agent's configuration or of
its recipe. Nothing a proposal holds takes effect until a handler approves it, and
the approval makes the new version."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, func, insert, select, update

from backend import agent_service
from backend.auth import Approver, agent_key
from backend.db import DB, first_row, now
from backend.models import Proposal, ProposalDecision, RecordedDecision
from backend.recipes import newest_recipe
from backend.rounds import find_round, move, require_open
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


def make(db: Connection, proposal: dict[str, Any], approved: dict[str, Any]) -> None:
    """Make the version an approved proposal holds: a configuration version to try
    in its round, or the newest recipe."""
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
        return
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


@router.post(
    "/rounds/{round_id}/proposals/{proposal_id}/decision",
    operation_id="decide_proposal",
    status_code=202,
)
def decide_proposal(
    round_id: str, proposal_id: int, body: ProposalDecision, handler: Approver
) -> dict[str, Any]:
    """Pass a handler's decision on a proposal to the agent's service."""
    decision = {"proposal_id": proposal_id, **body.model_dump()}
    return agent_service.decide_proposal(
        round_id, decision | {"handler": handler["name"]}
    )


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


@router.post(
    "/improver/rounds/{round_id}/proposals/{proposal_id}/decision",
    operation_id="record_proposal_decision",
    dependencies=[Depends(agent_key)],
)
def record_proposal_decision(
    round_id: str, proposal_id: int, body: RecordedDecision, db: DB
) -> dict[str, Any]:
    """Record a handler's decision on a proposal: an approval makes its version."""
    with db.begin():
        require_open(find_round(db, round_id))
        proposal = find_proposal(db, round_id, proposal_id)
        if proposal["status"] != "waiting":
            raise HTTPException(409, f"Proposal {proposal_id} is {proposal['status']}")
        approve = body.decision == "approve"
        decided = {"decided_by": body.handler, "decided_at": now()}
        db.execute(
            update(proposals)
            .where(proposals.c.proposal_id == proposal_id)
            .values(
                status="approved" if approve else "rejected",
                rejection=None if approve else body.reason,
                **decided,
            )
        )
        if approve:
            make(
                db,
                proposal,
                {"approved_by": body.handler, "approved_at": decided["decided_at"]},
            )
        move(db, round_id, stage="improving")
    return find_proposal(db, round_id, proposal_id)
