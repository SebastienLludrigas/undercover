"""The Configuration page's view: every version of the claim agent's configuration
with its status, its scores and what it changed."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select

from backend.auth import signed_in
from backend.db import DB, all_rows
from backend.evaluations import version_scores
from backend.tables import configuration_versions as versions
from backend.versions import change, current_version

router = APIRouter(prefix="/api", dependencies=[Depends(signed_in)])


@router.get("/configuration", operation_id="get_configuration")
def get_configuration(db: DB) -> list[dict[str, Any]]:
    """List the versions, newest first, each with its scores and what it changed."""
    found = all_rows(db, select(versions).order_by(versions.c.version.desc()))
    by_number = {row["version"]: row for row in found}
    current = current_version(db)["version"]
    scores = version_scores(db, list(by_number))
    return [
        {
            **row,
            "current": row["version"] == current,
            "change": change(row, by_number.get(row["based_on"])),
            "scores": scores[row["version"]],
        }
        for row in found
    ]
