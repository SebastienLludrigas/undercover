"""Runs of the claim agents: dispatches, with their claims, model cost and time, and
a dispatch's summary of where its claims stand once it finishes."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy import Connection, Select, delete, func, insert, select, update

from backend import agent_service
from backend.db import DB, all_rows, first_row, now
from backend.models import OpenDispatch, RunClaims, StartDispatch
from backend.tables import claims, decisions, model_calls, run_claims, runs, work_times

router = APIRouter(prefix="/api")

RUN = [column for column in runs.c if column is not runs.c.run_no]

WORKED = ("in_progress", "waiting")


def find_run(db: Connection, run_id: str) -> dict[str, Any]:
    """Return the run's record, or raise a 404."""
    run = first_row(db, select(*RUN).where(runs.c.run_id == run_id))
    if run is None:
        raise HTTPException(404, f"Run {run_id} not found")
    return run


def require_running(run: dict[str, Any]) -> None:
    """Raise a 409 unless the run is running."""
    if run["status"] != "running":
        raise HTTPException(409, f"Run {run['run_id']} is {run['status']}, not running")


def claims_in(run_id: str) -> Select[*tuple[Any, ...]]:
    """The run's claims in order, each with where it stands, and the start of its
    first stretch, its seconds and its model cost in the run."""
    stretches = (
        select(
            work_times.c.claim_id,
            func.min(work_times.c.started_at).label("started_at"),
            func.sum(work_times.c.seconds).label("seconds"),
        )
        .where(work_times.c.run_id == run_id)
        .group_by(work_times.c.claim_id)
        .subquery()
    )
    costs = (
        select(model_calls.c.claim_id, func.sum(model_calls.c.cost).label("cost"))
        .where(model_calls.c.run_id == run_id)
        .group_by(model_calls.c.claim_id)
        .subquery()
    )
    return (
        select(
            run_claims.c.claim_id,
            claims.c.status,
            decisions.c.decision,
            decisions.c.payout,
            stretches.c.started_at,
            func.coalesce(stretches.c.seconds, 0).label("seconds"),
            func.coalesce(costs.c.cost, 0).label("cost"),
        )
        .join_from(run_claims, claims)
        .outerjoin(decisions, decisions.c.claim_id == run_claims.c.claim_id)
        .outerjoin(stretches, stretches.c.claim_id == run_claims.c.claim_id)
        .outerjoin(costs, costs.c.claim_id == run_claims.c.claim_id)
        .where(run_claims.c.run_id == run_id)
        .order_by(run_claims.c.position)
    )


def seconds(run: dict[str, Any]) -> float | None:
    """The whole run's time, from its start to its finish, once it has one."""
    if run["finished_at"] is None:
        return None
    started = datetime.fromisoformat(run["started_at"])
    return (datetime.fromisoformat(run["finished_at"]) - started).total_seconds()


def full_run(db: Connection, run_id: str) -> dict[str, Any]:
    """Return the run with its claims, its model cost and its time, or raise a 404."""
    run = find_run(db, run_id)
    cost = select(func.coalesce(func.sum(model_calls.c.cost), 0)).where(
        model_calls.c.run_id == run_id
    )
    return {
        **run,
        "claims": all_rows(db, claims_in(run_id)),
        "cost": db.scalar(cost),
        "seconds": seconds(run),
    }


def summary(found: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum up where a dispatch's claims stand, each counted once: an approval held
    for a sign-off counts as approved, and a claim in progress or back in the queue
    is unfinished."""
    settled = [c for c in found if c["status"] in ("decided", "waiting_for_sign_off")]
    counted = [c["decision"] for c in settled]
    return {
        "approved": counted.count("approve"),
        "declined": counted.count("decline"),
        "referred": counted.count("refer"),
        "waiting_for_sign_off": [
            {"claim_id": c["claim_id"], "payout": c["payout"]}
            for c in found
            if c["status"] == "waiting_for_sign_off"
        ],
        "left_for_handler": [
            c["claim_id"] for c in found if c["status"] == "left_for_handler"
        ],
        "unfinished": [c["claim_id"] for c in found if c["status"] in WORKED],
    }


def require_claims(db: Connection, claim_ids: list[str]) -> None:
    """Raise a 404 for the first claim that isn't in our records."""
    query = select(claims.c.claim_id).where(claims.c.claim_id.in_(claim_ids))
    known = set(db.scalars(query))
    for claim_id in claim_ids:
        if claim_id not in known:
            raise HTTPException(404, f"Claim {claim_id} not found")


@router.post("/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(body: StartDispatch) -> dict[str, Any]:
    """Ask the agent's service to start a dispatch with N claim agents at once."""
    return agent_service.start_dispatch(body.n)


@router.post("/runs/dispatches", operation_id="open_dispatch")
def open_dispatch(body: OpenDispatch, db: DB) -> dict[str, Any]:
    """Open a running dispatch with its N, model and reasoning effort."""
    with db.begin():
        db.execute(
            insert(runs).values(
                **body.model_dump(), kind="dispatch", status="running", started_at=now()
            )
        )
    return full_run(db, body.run_id)


@router.get("/dispatches/latest", operation_id="get_latest_dispatch")
def get_latest_dispatch(db: DB) -> dict[str, Any] | None:
    """Get the latest dispatch with its claims, or null when there is none."""
    query = (
        select(runs.c.run_id)
        .where(runs.c.kind == "dispatch")
        .order_by(runs.c.run_no.desc())
        .limit(1)
    )
    run_id = db.scalar(query)
    return full_run(db, run_id) if run_id else None


@router.get("/runs/{run_id}", operation_id="get_run")
def get_run(run_id: str, db: DB) -> dict[str, Any]:
    """Get a run with its claims, model cost, time and, once finished, summary."""
    return full_run(db, run_id)


@router.get("/runs/{run_id}/claims-to-work", operation_id="list_claims_to_work")
def list_claims_to_work(run_id: str, db: DB) -> list[str]:
    """List the ids of the claims a run should work, oldest submitted first."""
    if find_run(db, run_id)["kind"] == "dispatch":
        query = select(claims.c.claim_id).where(
            claims.c.status.in_(WORKED), claims.c.copy_of.is_(None)
        )
    else:
        query = (
            select(claims.c.claim_id)
            .join_from(claims, run_claims)
            .where(run_claims.c.run_id == run_id, claims.c.status == "waiting")
        )
    return list(db.scalars(query.order_by(claims.c.submitted_on, claims.c.claim_id)))


@router.put("/runs/{run_id}/claims", operation_id="record_run_claims")
def record_run_claims(run_id: str, body: RunClaims, db: DB) -> dict[str, Any]:
    """Record the claims a running run works, in the order it works them."""
    with db.begin():
        require_running(find_run(db, run_id))
        require_claims(db, body.claim_ids)
        db.execute(delete(run_claims).where(run_claims.c.run_id == run_id))
        rows = [
            {"run_id": run_id, "claim_id": claim_id, "position": position}
            for position, claim_id in enumerate(body.claim_ids)
        ]
        if rows:
            db.execute(insert(run_claims), rows)
    return full_run(db, run_id)


@router.post("/runs/stop", operation_id="stop_runs")
def stop_runs(db: DB) -> list[str]:
    """Mark every running run stopped, and list their ids."""
    with db.begin():
        running = list(
            db.scalars(select(runs.c.run_id).where(runs.c.status == "running"))
        )
        db.execute(
            update(runs).where(runs.c.run_id.in_(running)).values(status="stopped")
        )
    return running


@router.post("/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: str, db: DB) -> dict[str, Any]:
    """Finish a running run, and give a dispatch its summary."""
    with db.begin():
        run = find_run(db, run_id)
        require_running(run)
        found = all_rows(db, claims_in(run_id))
        summed = summary(found) if run["kind"] == "dispatch" else None
        db.execute(
            update(runs)
            .where(runs.c.run_id == run_id)
            .values(status="finished", finished_at=now(), summary=summed)
        )
    return full_run(db, run_id)
