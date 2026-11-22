"""What the agent's work on a claim costs: each model call's tokens and cost, and
the time of each stretch of work, with the run it happened in, if any."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import Connection, Table, insert

from backend.auth import agent_key
from backend.claims import find_claim
from backend.db import DB, now
from backend.models import ModelCall, WorkTime
from backend.runs import find_run
from backend.tables import model_calls, work_times

router = APIRouter(prefix="/api/claims/{claim_id}", dependencies=[Depends(agent_key)])


def add(db: Connection, table: Table, claim_id: str, values: dict[str, Any]) -> Any:
    """Add a record of the claim's work, after checking its claim and run."""
    with db.begin():
        find_claim(db, claim_id)
        if values["run_id"] is not None:
            find_run(db, values["run_id"])
        query = insert(table).values(claim_id=claim_id, **values).returning(*table.c)
        return dict(db.execute(query).mappings().one())


@router.post("/model-calls", operation_id="record_model_call")
def record_model_call(claim_id: str, body: ModelCall, db: DB) -> dict[str, Any]:
    """Record one model call of the agent's work on a claim: its tokens and cost."""
    return add(db, model_calls, claim_id, {**body.model_dump(), "created_at": now()})


@router.post("/work-times", operation_id="record_work_time")
def record_work_time(claim_id: str, body: WorkTime, db: DB) -> dict[str, Any]:
    """Record one stretch of the agent's work on a claim, with its start and seconds."""
    return add(db, work_times, claim_id, body.model_dump())
