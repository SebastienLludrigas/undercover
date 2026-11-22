"""The platform's settings: the approval limit and the improvement settings, which a
handler who can sign off over the limit may change, and the models allowed, which
are set in data/models.json."""

import os
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import Connection, insert, select, update

from backend.auth import Approver, signed_in
from backend.db import DB, all_rows, now, setting
from backend.models import PlatformSettings
from backend.tables import setting_changes, settings

router = APIRouter(prefix="/api")

EDITABLE = list(PlatformSettings.model_fields)


def current_settings(db: Connection) -> dict[str, Any]:
    """Return the value of every setting a handler can change."""
    return {key: setting(db, key) for key in EDITABLE}


def models_allowed(db: Connection) -> dict[str, Any]:
    """Return the models the claim agent may use, with their reasoning efforts and
    prices: with MODEL_NAME set, that model alone, at `default` and free."""
    name = os.getenv("MODEL_NAME")
    if name:
        free = {"input": 0, "output": 0}
        return {
            name: {"reasoning_efforts": ["default"], "price_per_million_tokens": free}
        }
    return setting(db, "models_allowed")


@router.get("/settings", operation_id="get_settings", dependencies=[Depends(signed_in)])
def get_settings(db: DB) -> dict[str, Any]:
    """Get the settings, their changes newest first and the models allowed."""
    changes = select(setting_changes).order_by(setting_changes.c.change_id.desc())
    return {
        "values": current_settings(db),
        "changes": all_rows(db, changes),
        "models_allowed": models_allowed(db),
    }


@router.put("/settings", operation_id="change_settings")
def change_settings(
    body: PlatformSettings, handler: Approver, db: DB
) -> dict[str, Any]:
    """Change the settings as the signed-in handler, recording each one changed."""
    with db.begin():
        values = body.model_dump()
        before = current_settings(db)
        for key in [key for key in EDITABLE if values[key] != before[key]]:
            db.execute(
                update(settings).where(settings.c.key == key).values(value=values[key])
            )
            db.execute(
                insert(setting_changes).values(
                    key=key,
                    value=values[key],
                    changed_by=handler["name"],
                    changed_at=now(),
                )
            )
    return get_settings(db)
