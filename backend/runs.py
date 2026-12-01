"""Runs of the claim agents: dispatches, with their claims, model cost and time, and
a dispatch's summary of where its claims stand once it finishes."""

import uuid
from datetime import datetime
from functools import partial
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import (
    ColumnElement,
    Connection,
    Select,
    Subquery,
    and_,
    delete,
    func,
    insert,
    or_,
    select,
    update,
)

from backend import agent_service
from backend.agent_work import quiet_since, take_turn
from backend.auth import agent_key, agent_or_handler, signed_in
from backend.db import DB, all_rows, first_row, now
from backend.grades import grade_evaluation
from backend.invocations import hand_over
from backend.models import RunClaims, StartDispatch, StopReason
from backend.round_state import find_round
from backend.rounds import can_spend
from backend.tables import claims, decisions, model_calls, run_claims, runs, work_times
from backend.versions import current_version, model_settings

router = APIRouter(prefix="/api")

RUN = [column for column in runs.c if column is not runs.c.run_no]

WORKED = ("in_progress", "waiting", "sent_back")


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


def claims_in(run_ids: list[str]) -> Select[*tuple[Any, ...]]:
    """The runs' claims in order, each with its run, where it stands, and the start
    of its first stretch, its seconds and its model cost in its run."""
    stretches = (
        select(
            work_times.c.run_id,
            work_times.c.claim_id,
            func.min(work_times.c.started_at).label("started_at"),
            func.sum(work_times.c.seconds).label("seconds"),
        )
        .where(work_times.c.run_id.in_(run_ids))
        .group_by(work_times.c.run_id, work_times.c.claim_id)
        .subquery()
    )
    costs = (
        select(
            model_calls.c.run_id,
            model_calls.c.claim_id,
            func.sum(model_calls.c.cost).label("cost"),
        )
        .where(model_calls.c.run_id.in_(run_ids))
        .group_by(model_calls.c.run_id, model_calls.c.claim_id)
        .subquery()
    )
    return (
        select(
            run_claims.c.run_id,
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
        .outerjoin(stretches, in_same_run(stretches))
        .outerjoin(costs, in_same_run(costs))
        .where(run_claims.c.run_id.in_(run_ids))
        .order_by(run_claims.c.run_id, run_claims.c.position)
    )


def in_same_run(found: Subquery) -> ColumnElement[bool]:
    """Match a claim's rows in found with the claim in its run."""
    return and_(
        found.c.run_id == run_claims.c.run_id,
        found.c.claim_id == run_claims.c.claim_id,
    )


def seconds(run: dict[str, Any]) -> float | None:
    """The whole run's time, from its start to its finish, once it has one."""
    if run["finished_at"] is None:
        return None
    started = datetime.fromisoformat(run["started_at"])
    return (datetime.fromisoformat(run["finished_at"]) - started).total_seconds()


def with_claims(db: Connection, found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give each run its claims, its model cost and its time, in the same few
    queries however many runs there are."""
    run_ids = [run["run_id"] for run in found]
    claims_of: dict[str, list[dict[str, Any]]] = {run_id: [] for run_id in run_ids}
    for claim in all_rows(db, claims_in(run_ids)):
        claims_of[claim.pop("run_id")].append(claim)
    cost = (
        select(model_calls.c.run_id, func.sum(model_calls.c.cost).label("cost"))
        .where(model_calls.c.run_id.in_(run_ids))
        .group_by(model_calls.c.run_id)
    )
    costs = {row.run_id: row.cost for row in db.execute(cost)}
    return [
        {
            **run,
            "claims": claims_of[run["run_id"]],
            "cost": costs.get(run["run_id"], 0),
            "seconds": seconds(run),
        }
        for run in found
    ]


def full_run(db: Connection, run_id: str) -> dict[str, Any]:
    """Return the run with its claims, its model cost and its time, or raise a 404."""
    return with_claims(db, [find_run(db, run_id)])[0]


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


def not_held_by_a_resume() -> ColumnElement[bool]:
    """A claim in progress that no resume holds: one the app has heard nothing
    about from a resume for five minutes, or ever."""
    heard_at = claims.c.resume_heard_at
    return or_(heard_at.is_(None), heard_at < quiet_since())


def require_claims(db: Connection, claim_ids: list[str]) -> None:
    """Raise a 404 for the first claim that isn't in our records."""
    query = select(claims.c.claim_id).where(claims.c.claim_id.in_(claim_ids))
    known = set(db.scalars(query))
    for claim_id in claim_ids:
        if claim_id not in known:
            raise HTTPException(404, f"Claim {claim_id} not found")


def create_dispatch(db: Connection, run_id: str, n: int) -> None:
    """Create a running dispatch with N claim agents on the current version, with
    the model it runs on, as heard from now."""
    version = current_version(db)
    model, reasoning_effort = model_settings(version)
    started = now()
    db.execute(
        insert(runs).values(
            run_id=run_id,
            kind="dispatch",
            n=n,
            model=model,
            reasoning_effort=reasoning_effort,
            version=version["version"],
            status="running",
            started_at=started,
            heard_at=started,
        )
    )


def change_running(db: Connection, run_id: str, **values: Any) -> None:
    """Change a run while it's running, or raise a 404 or a 409."""
    changed = db.execute(
        update(runs)
        .where(runs.c.run_id == run_id, runs.c.status == "running")
        .values(**values)
    )
    if changed.rowcount == 0:
        require_running(find_run(db, run_id))


def stop_running(db: Connection, run_id: str, reason: str) -> None:
    """Stop a run with why if it's still running, and leave it as it is otherwise."""
    db.execute(
        update(runs)
        .where(runs.c.run_id == run_id, runs.c.status == "running")
        .values(status="stopped", stop_reason=reason)
    )


@router.post(
    "/dispatches",
    operation_id="start_dispatch",
    status_code=202,
    dependencies=[Depends(signed_in)],
)
def start_dispatch(body: StartDispatch, db: DB) -> dict[str, str]:
    """Start a dispatch with N claim agents, and hand it over to the agent."""
    run_id = str(uuid.uuid4())
    with db.begin():
        take_turn(db)
        create_dispatch(db, run_id, body.n)
    hand_over(
        db,
        partial(agent_service.work_run, run_id),
        partial(stop_running, db, run_id),
    )
    return {"run_id": run_id}


@router.get(
    "/dispatches/latest",
    operation_id="get_latest_dispatch",
    dependencies=[Depends(signed_in)],
)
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


@router.get(
    "/runs/{run_id}", operation_id="get_run", dependencies=[Depends(agent_or_handler)]
)
def get_run(run_id: str, db: DB) -> dict[str, Any]:
    """Get a run with its claims, model cost, time and, once finished, summary."""
    return full_run(db, run_id)


@router.get(
    "/runs/{run_id}/claims-to-work",
    operation_id="list_claims_to_work",
    dependencies=[Depends(agent_key)],
)
def list_claims_to_work(run_id: str, db: DB) -> list[str]:
    """List the ids of the claims a run should work, oldest submitted first."""
    if find_run(db, run_id)["kind"] == "dispatch":
        query = select(claims.c.claim_id).where(
            claims.c.copy_of.is_(None),
            or_(
                claims.c.status.in_(("waiting", "sent_back")),
                and_(claims.c.status == "in_progress", not_held_by_a_resume()),
            ),
        )
    else:
        query = (
            select(claims.c.claim_id)
            .join_from(claims, run_claims)
            .where(run_claims.c.run_id == run_id, claims.c.status == "waiting")
        )
    return list(db.scalars(query.order_by(claims.c.submitted_on, claims.c.claim_id)))


@router.put(
    "/runs/{run_id}/claims",
    operation_id="record_run_claims",
    dependencies=[Depends(agent_key)],
)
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


@router.post(
    "/runs/{run_id}/heartbeat",
    operation_id="run_heartbeat",
    dependencies=[Depends(agent_key)],
)
def run_heartbeat(run_id: str, db: DB) -> dict[str, Any]:
    """Hear that the agent is still at work on a running run."""
    with db.begin():
        change_running(db, run_id, heard_at=now())
    return find_run(db, run_id)


@router.post(
    "/runs/{run_id}/stop", operation_id="stop_run", dependencies=[Depends(agent_key)]
)
def stop_run(run_id: str, body: StopReason, db: DB) -> dict[str, Any]:
    """Stop a run whose work ended, with why, if it's still running."""
    with db.begin():
        stop_running(db, run_id, body.reason)
    return full_run(db, run_id)


def cut_short(db: Connection, run: dict[str, Any]) -> bool:
    """Whether a round's evaluation left claims unstarted because its round stopped
    or spent its limit."""
    if run["round_id"] is None:
        return False
    unstarted = (
        select(run_claims.c.claim_id)
        .join(claims)
        .where(run_claims.c.run_id == run["run_id"], claims.c.status == "waiting")
    )
    found = find_round(db, run["round_id"])
    return first_row(db, unstarted) is not None and not can_spend(db, found)


@router.post(
    "/runs/{run_id}/finish",
    operation_id="finish_run",
    dependencies=[Depends(agent_key)],
)
def finish_run(run_id: str, db: DB) -> dict[str, Any]:
    """Finish a running run, grading or summing it up; a stopped one stays so."""
    with db.begin():
        run = find_run(db, run_id)
        if run["status"] == "stopped":
            return full_run(db, run_id)
        require_running(run)
        status = "stopped" if cut_short(db, run) else "finished"
    if run["kind"] == "evaluation" and status == "finished":
        grade_evaluation(db, run_id)
    with db.begin():
        found = all_rows(db, claims_in([run_id]))
        summed = summary(found) if run["kind"] == "dispatch" else None
        db.execute(
            update(runs)
            .where(runs.c.run_id == run_id, runs.c.status == "running")
            .values(status=status, finished_at=now(), summary=summed)
        )
    return full_run(db, run_id)
