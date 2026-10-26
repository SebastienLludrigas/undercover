"""Runs of the agent over the queue: the cap, the to-do list and the summary."""

import json
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.db import DB, decode, now
from backend.models import FinishRun, StartRun, Todos

router = APIRouter(prefix="/api/runs")


def started(db: sqlite3.Connection, run_id: str) -> int:
    """Count the claims a run has started."""
    query = "SELECT count(*) FROM claims WHERE run_id = ?"
    return db.execute(query, (run_id,)).fetchone()[0]


def remaining(db: sqlite3.Connection, run: dict[str, Any]) -> list[str]:
    """List the waiting claims the run started, then the waiting claims it hasn't,
    up to the room left under its cap."""
    rows = db.execute(
        "SELECT claim_id, run_id FROM claims WHERE status = 'waiting' ORDER BY claim_id"
    ).fetchall()
    ours = [row["claim_id"] for row in rows if row["run_id"] == run["run_id"]]
    others = [row["claim_id"] for row in rows if row["run_id"] != run["run_id"]]
    return ours + others[: run["cap"] - started(db, run["run_id"])]


def find_run(db: sqlite3.Connection, run_id: str) -> dict[str, Any]:
    """Return the run with the claims it should still work, or raise a 404."""
    row = db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Run {run_id} not found")
    run = decode(row)
    return {**run, "remaining": remaining(db, run)}


@router.post("", operation_id="start_run")
def start_run(body: StartRun, db: DB) -> dict[str, Any]:
    """Open a run of the agent over the queue, capped at a number of claims."""
    with db:
        db.execute(
            "INSERT INTO runs (run_id, cap, todos, started_at) VALUES (?, ?, '[]', ?)",
            (body.run_id, body.cap, now()),
        )
    return find_run(db, body.run_id)


@router.get("/latest", operation_id="get_latest_run")
def get_latest_run(db: DB) -> dict[str, Any] | None:
    """Get the latest run, or null when there is none."""
    row = db.execute("SELECT run_id FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
    return find_run(db, row["run_id"]) if row else None


@router.get("/{run_id}", operation_id="get_run")
def get_run(run_id: str, db: DB) -> dict[str, Any]:
    """Get a run with its to-do list, summary and the claims it should still work."""
    return find_run(db, run_id)


@router.put("/{run_id}/todos", operation_id="update_todos")
def update_todos(run_id: str, body: Todos, db: DB) -> dict[str, Any]:
    """Replace a run's to-do list."""
    find_run(db, run_id)
    todos = json.dumps([todo.model_dump() for todo in body.todos])
    with db:
        db.execute("UPDATE runs SET todos = ? WHERE run_id = ?", (todos, run_id))
    return find_run(db, run_id)


@router.post("/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: str, body: FinishRun, db: DB) -> dict[str, Any]:
    """Record a run's summary and the time it finished."""
    find_run(db, run_id)
    with db:
        db.execute(
            "UPDATE runs SET summary = ?, finished_at = ? WHERE run_id = ?",
            (body.summary, now(), run_id),
        )
    return find_run(db, run_id)
