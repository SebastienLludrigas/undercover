"""A round's verdict on the version it tried, by the business's rule on the held-out
set: kept, so it becomes the current version, or rolled back."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, update

from backend.auth import agent_key
from backend.db import DB
from backend.evaluations import version_scores
from backend.round_state import find_round, move, require_open
from backend.rounds import needs, round_view
from backend.scores import keep_or_roll_back
from backend.tables import configuration_versions
from backend.versions import current_version

router = APIRouter(prefix="/api", dependencies=[Depends(agent_key)])


def judge(
    db: Connection, found: dict[str, Any], current: int
) -> tuple[bool, str, dict[str, Any]]:
    """Keep or roll back the version a round tried, against the current version,
    and say why, with the held-out scores of both."""
    scores = version_scores(db, [current, found["version"]])
    before = scores[current]["held_out"]
    after = scores[found["version"]]["held_out"]
    held_out = {"held_out_before": before, "held_out_after": after}
    if after is None or needs(db, found["version"]):
        return False, "its evaluations didn't all finish", held_out
    if before is None or needs(db, current):
        return False, "the current version's evaluations didn't all finish", held_out
    kept, why = keep_or_roll_back(after, before, found["settings"])
    return kept, why, held_out


@router.post("/improver/rounds/{round_id}/verdict", operation_id="record_verdict")
def record_verdict(round_id: str, db: DB) -> dict[str, Any]:
    """Keep or roll back the version the round tried, by the rule, and say why."""
    with db.begin():
        found = find_round(db, round_id)
        require_open(found)
        if found["version"] is None or found["verdict"] is not None:
            raise HTTPException(
                409, f"Round {found['round_no']} has no version waiting for a verdict"
            )
        kept, why, held_out = judge(db, found, current_version(db)["version"])
        verdict = "kept" if kept else "rolled_back"
        db.execute(
            update(configuration_versions)
            .where(configuration_versions.c.version == found["version"])
            .values(status=verdict, why=why)
        )
        move(db, round_id, verdict=verdict, why=why, stage="improving", **held_out)
    return round_view(db, round_id)
