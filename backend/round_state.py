"""Where a round stands: finding it, moving it on, and stopping it with its
running evaluation. The agent's one turn at work stops rounds too, so this
imports no router."""

from typing import Any

from fastapi import HTTPException
from sqlalchemy import ColumnElement, Connection, and_, select, update

from backend.db import first_row, now
from backend.tables import configuration_versions, rounds, runs

WAITING = ("waiting_for_change", "waiting_for_recipe")
"""The stages where a round waits for a handler."""

WORKING = and_(rounds.c.status == "open", rounds.c.stage.not_in(WAITING))
"""A round the agent is working on: open, with no proposal waiting for a
handler."""


def find_round(db: Connection, round_id: str) -> dict[str, Any]:
    """Return the round's record, or raise a 404."""
    found = first_row(db, select(rounds).where(rounds.c.round_id == round_id))
    if found is None:
        raise HTTPException(404, f"Round {round_id} not found")
    return found


def require_open(found: dict[str, Any]) -> None:
    """Raise a 409 unless the round is open."""
    if found["status"] != "open":
        raise HTTPException(409, f"Round {found['round_no']} is {found['status']}")


def move(db: Connection, round_id: str, **values: Any) -> None:
    """Change a round's record."""
    db.execute(update(rounds).where(rounds.c.round_id == round_id).values(**values))


def roll_back_unjudged(db: Connection, found: dict[str, Any], why: str) -> None:
    """Roll back the version a round was trying if its verdict hadn't come. After
    the verdict, the verdict stands."""
    if found["version"] is not None and found["verdict"] is None:
        db.execute(
            update(configuration_versions)
            .where(configuration_versions.c.version == found["version"])
            .values(status="rolled_back", why=why)
        )


def stop(
    db: Connection,
    found: dict[str, Any],
    reason: str,
    *still: ColumnElement[bool],
    stopped_by: str | None = None,
) -> bool:
    """Stop a round that's open and still meets the conditions given, with why and
    the handler who stopped it, if one did. Roll back a version it was trying
    without a verdict, and stop its running evaluation with the same reason.
    Return whether it stopped."""
    stopped = db.execute(
        update(rounds)
        .where(
            rounds.c.round_id == found["round_id"], rounds.c.status == "open", *still
        )
        .values(
            status="stopped",
            stage="stopped",
            stopped_by=stopped_by,
            stop_reason=reason,
            finished_at=now(),
        )
    )
    if stopped.rowcount == 0:
        return False
    roll_back_unjudged(db, found, "its round was stopped")
    db.execute(
        update(runs)
        .where(runs.c.round_id == found["round_id"], runs.c.status == "running")
        .values(status="stopped", stop_reason=reason)
    )
    return True
