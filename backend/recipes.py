"""The improver's recipe, in versions: the steps each round follows. A round
follows the newest."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import Connection, select

from backend.auth import agent_key, signed_in
from backend.db import DB, all_rows
from backend.diffs import diff
from backend.tables import recipe_versions as recipes

router = APIRouter(prefix="/api")


def newest_recipe(db: Connection) -> dict[str, Any]:
    """Return the newest version of the recipe."""
    query = select(recipes).order_by(recipes.c.version.desc()).limit(1)
    return dict(db.execute(query).mappings().one())


def recipe_change(
    found: dict[str, Any], before: dict[str, Any] | None
) -> dict[str, Any] | None:
    """What a recipe changed from the version before it, if any."""
    if before is None:
        return None
    return {
        "from_version": before["version"],
        "recipe": diff(before["recipe"], found["recipe"]),
    }


@router.get(
    "/improver/recipes/current",
    operation_id="get_current_recipe",
    dependencies=[Depends(agent_key)],
)
def get_current_recipe(db: DB) -> dict[str, Any]:
    """Get the newest version of the improver's recipe."""
    return newest_recipe(db)


@router.get("/recipes", operation_id="list_recipes", dependencies=[Depends(signed_in)])
def list_recipes(db: DB) -> list[dict[str, Any]]:
    """List the recipe's versions, newest first, each with what it changed."""
    found = all_rows(db, select(recipes).order_by(recipes.c.version.desc()))
    by_number = {row["version"]: row for row in found}
    return [
        {**row, "change": recipe_change(row, by_number.get(row["version"] - 1))}
        for row in found
    ]
