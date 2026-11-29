"""The claim agent's configuration, in versions: its instructions, model and
reasoning effort. The current version is the newest one kept."""

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, select

from backend.auth import agent_key
from backend.db import DB, first_row
from backend.diffs import diff
from backend.tables import configuration_versions as versions

router = APIRouter(prefix="/api", dependencies=[Depends(agent_key)])

CONFIGURATION = [
    versions.c.version,
    versions.c.instructions,
    versions.c.model,
    versions.c.reasoning_effort,
]
"""What the claim agent is built from, with no scores."""


def current_version(db: Connection) -> dict[str, Any]:
    """Return the current version's configuration: the newest one kept."""
    query = (
        select(*CONFIGURATION)
        .where(versions.c.status == "kept")
        .order_by(versions.c.version.desc())
        .limit(1)
    )
    return dict(db.execute(query).mappings().one())


def model_settings(version: dict[str, Any]) -> tuple[str, str]:
    """Return a run's model and reasoning effort: the model in MODEL_NAME at
    `default`, which sets none, or the version's, as the agent's harness does."""
    name = os.getenv("MODEL_NAME")
    if name:
        return name, "default"
    return version["model"], version["reasoning_effort"]


def find_version(db: Connection, version: int) -> dict[str, Any]:
    """Return a version's configuration, or raise a 404."""
    found = first_row(db, select(*CONFIGURATION).where(versions.c.version == version))
    if found is None:
        raise HTTPException(404, f"Version {version} not found")
    return found


def change(
    found: dict[str, Any], before: dict[str, Any] | None
) -> dict[str, Any] | None:
    """What a version changed from the version it was built on, if any."""
    if before is None:
        return None
    return {
        "from_version": before["version"],
        "instructions": diff(before["instructions"], found["instructions"]),
        "model": [before["model"], found["model"]],
        "reasoning_effort": [before["reasoning_effort"], found["reasoning_effort"]],
    }


@router.get("/versions/current", operation_id="get_current_version")
def get_current_version(db: DB) -> dict[str, Any]:
    """Get the current version of the claim agent's configuration."""
    return current_version(db)


@router.get("/versions/{version}", operation_id="get_version")
def get_version(version: int, db: DB) -> dict[str, Any]:
    """Get one version of the claim agent's configuration."""
    return find_version(db, version)
