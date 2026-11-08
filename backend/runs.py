"""Runs of the agent over the queue: the cap, the to-do list and the summary."""

from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy import Connection, func, insert, select, update

from backend.db import DB, all_rows, first_row, now
from backend.models import FinishRun, StartRun, Todos
from backend.tables import claims, runs

router = APIRouter(prefix="/api/runs")

RUN = [column for column in runs.c if column is not runs.c.run_no]


def started(db: Connection, run_id: str) -> int:
    """Count the claims a run has started."""
    query = select(func.count()).select_from(claims).where(claims.c.run_id == run_id)
    return db.execute(query).scalar_one()


def remaining(db: Connection, run: dict[str, Any]) -> list[str]:
    """List the waiting claims the run started, then the waiting claims it hasn't,
    up to the room left under its cap."""
    rows = all_rows(
        db,
        select(claims.c.claim_id, claims.c.run_id)
        .where(claims.c.status == "waiting")
        .order_by(claims.c.claim_id),
    )
    ours = [row["claim_id"] for row in rows if row["run_id"] == run["run_id"]]
    others = [row["claim_id"] for row in rows if row["run_id"] != run["run_id"]]
    return ours + others[: run["cap"] - started(db, run["run_id"])]


def find_run(db: Connection, run_id: str) -> dict[str, Any]:
    """Return the run with the claims it should still work, or raise a 404."""
    run = first_row(db, select(*RUN).where(runs.c.run_id == run_id))
    if run is None:
        raise HTTPException(404, f"Run {run_id} not found")
    return {**run, "remaining": remaining(db, run)}


def lock_run(db: Connection, run_id: str) -> None:
    """Lock the run's row until the transaction ends, or raise a 404."""
    query = select(runs.c.run_id).where(runs.c.run_id == run_id).with_for_update()
    if db.scalar(query) is None:
        raise HTTPException(404, f"Run {run_id} not found")


@router.post("", operation_id="start_run")
def start_run(body: StartRun, db: DB) -> dict[str, Any]:
    """Open a run of the agent over the queue, capped at a number of claims."""
    with db.begin():
        db.execute(
            insert(runs).values(
                run_id=body.run_id, cap=body.cap, todos=[], started_at=now()
            )
        )
    return find_run(db, body.run_id)


@router.get("/latest", operation_id="get_latest_run")
def get_latest_run(db: DB) -> dict[str, Any] | None:
    """Get the latest run, or null when there is none."""
    query = select(runs.c.run_id).order_by(runs.c.run_no.desc()).limit(1)
    run_id = db.scalar(query)
    return find_run(db, run_id) if run_id else None


@router.get("/{run_id}", operation_id="get_run")
def get_run(run_id: str, db: DB) -> dict[str, Any]:
    """Get a run with its to-do list, summary and the claims it should still work."""
    return find_run(db, run_id)


@router.put("/{run_id}/todos", operation_id="update_todos")
def update_todos(run_id: str, body: Todos, db: DB) -> dict[str, Any]:
    """Replace a run's to-do list."""
    with db.begin():
        find_run(db, run_id)
        db.execute(
            update(runs)
            .where(runs.c.run_id == run_id)
            .values(todos=[todo.model_dump() for todo in body.todos])
        )
    return find_run(db, run_id)


@router.post("/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: str, body: FinishRun, db: DB) -> dict[str, Any]:
    """Record a run's summary and the time it finished."""
    with db.begin():
        find_run(db, run_id)
        db.execute(
            update(runs)
            .where(runs.c.run_id == run_id)
            .values(summary=body.summary, finished_at=now())
        )
    return find_run(db, run_id)
