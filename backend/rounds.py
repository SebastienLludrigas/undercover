"""Rounds of improvement: each one the improver's try at a better version of the
claim agent's configuration, the stage it has reached and what it has spent. A
round keeps the settings it started with. A handler who can sign off over the
limit starts and stops them."""

import uuid
from functools import partial
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, and_, func, insert, select, update

from backend import agent_service
from backend.agent_work import take_turn
from backend.auth import Approver, agent_key, signed_in
from backend.db import DB, all_rows, first_row, now
from backend.invocations import hand_over
from backend.models import ImproverCall, StopReason
from backend.recipes import newest_recipe, recipe_change
from backend.round_state import (
    WORKING,
    find_round,
    move,
    require_open,
    roll_back_unjudged,
    stop,
)
from backend.settings import current_settings, models_allowed
from backend.spending import left, spent_by_round
from backend.tables import (
    configuration_versions,
    improver_calls,
    proposals,
    recipe_versions,
    rounds,
    runs,
)
from backend.versions import change, current_version

router = APIRouter(prefix="/api")

COUNTED = and_(
    runs.c.kind == "evaluation",
    runs.c.round_id.is_not(None),
    runs.c.tiny.is_(False),
    runs.c.status == "finished",
)
"""The evaluations a version's scores count: the whole-set ones rounds ran on it
that finished."""

NEEDED = {"evaluation": 1, "held_out": 2}
"""How many evaluations of each set a version's scores need."""


def needs(db: Connection, version: int, outside: str | None = None) -> list[str]:
    """The sets a version still needs an evaluation on, once for each, leaving
    out the evaluations of the round `outside`."""
    query = (
        select(runs.c.eval_set, func.count())
        .where(COUNTED, runs.c.version == version)
        .group_by(runs.c.eval_set)
    )
    if outside is not None:
        query = query.where(runs.c.round_id != outside)
    done = {eval_set: count for eval_set, count in db.execute(query).all()}
    return [
        eval_set
        for eval_set, count in NEEDED.items()
        for _ in range(count - done.get(eval_set, 0))
    ]


def can_spend(db: Connection, found: dict[str, Any]) -> bool:
    """Whether a round is open with some of its spending limit left."""
    return found["status"] == "open" and left(db, found) > 0


def require_funds(db: Connection, round_id: str) -> None:
    """Raise a 409 unless the round is open with some of its spending limit left."""
    found = find_round(db, round_id)
    require_open(found)
    if not can_spend(db, found):
        raise HTTPException(
            409, f"Round {found['round_no']} has spent its spending limit"
        )


def progress(db: Connection, found: dict[str, Any]) -> dict[str, int] | None:
    """How many of the evaluations a round is running have started: the current
    version's first ones, or the three of the version it is trying."""
    if found["stage"] == "first_evaluations":
        version = current_version(db)["version"]
        of = len(needs(db, version, outside=found["round_id"]))
    elif found["stage"] == "evaluating":
        version, of = found["version"], sum(NEEDED.values())
    else:
        return None
    started = select(func.count()).where(
        runs.c.round_id == found["round_id"], runs.c.version == version
    )
    return {"started": db.execute(started).scalar_one(), "of": of}


def proposal_view(
    proposal: dict[str, Any],
    versions: dict[int, dict[str, Any]],
    recipes: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """A proposal with what it would change from what it was based on."""
    if proposal["kind"] == "change":
        found = change(proposal["content"], versions[proposal["based_on"]])
    else:
        found = recipe_change(proposal["content"], recipes[proposal["based_on"]])
    return {**proposal, "change": found}


def round_views(db: Connection, found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give each round its recipe, its progress, its proposals with their changes
    and what it has spent."""
    versions = {
        row["version"]: row for row in all_rows(db, select(configuration_versions))
    }
    recipes = {row["version"]: row for row in all_rows(db, select(recipe_versions))}
    round_ids = [row["round_id"] for row in found]
    proposals_of: dict[str, list[dict[str, Any]]] = {r: [] for r in round_ids}
    query = (
        select(proposals)
        .where(proposals.c.round_id.in_(round_ids))
        .order_by(proposals.c.proposal_id)
    )
    for proposal in all_rows(db, query):
        view = proposal_view(proposal, versions, recipes)
        proposals_of[proposal["round_id"]].append(view)
    costs = spent_by_round(db, round_ids)
    return [
        {
            **row,
            "recipe": recipes[row["recipe_version"]]["recipe"],
            "progress": progress(db, row),
            "proposals": proposals_of[row["round_id"]],
            "cost": costs[row["round_id"]],
        }
        for row in found
    ]


def round_view(db: Connection, round_id: str) -> dict[str, Any]:
    """Return the round with its progress, proposals and cost, or raise a 404."""
    return round_views(db, [find_round(db, round_id)])[0]


def create_round(db: Connection, round_id: str, started_by: str) -> None:
    """Create an open round on a thread of its own, on the newest recipe and the
    settings as they are, as heard from now, unless a round is open. It starts
    with the first evaluations the current version still needs, if any."""
    already = first_row(db, select(rounds).where(rounds.c.status == "open"))
    if already is not None:
        raise HTTPException(409, f"Round {already['round_no']} is open")
    first = needs(db, current_version(db)["version"])
    settings = {**current_settings(db), "models_allowed": models_allowed(db)}
    started = now()
    db.execute(
        insert(rounds).values(
            round_id=round_id,
            thread_id=str(uuid.uuid4()),
            started_by=started_by,
            status="open",
            stage="first_evaluations" if first else "improving",
            recipe_version=newest_recipe(db)["version"],
            settings=settings,
            started_at=started,
            heard_at=started,
        )
    )


@router.post("/rounds", operation_id="start_round", status_code=202)
def start_round(handler: Approver, db: DB) -> dict[str, str]:
    """Start a round of improvement, and hand it over to the agent."""
    round_id = str(uuid.uuid4())
    with db.begin():
        take_turn(db)
        create_round(db, round_id, handler["name"])

    def undo(reason: str) -> None:
        stop(db, find_round(db, round_id), reason)

    hand_over(db, partial(agent_service.work_round, round_id), undo)
    return {"round_id": round_id}


@router.post("/rounds/{round_id}/stop", operation_id="stop_round")
def stop_round(round_id: str, handler: Approver, db: DB) -> dict[str, Any]:
    """Stop an open round with its running evaluation, and tell the agent."""
    name = handler["name"]
    with db.begin():
        found = find_round(db, round_id)
        require_open(found)
        stop(db, found, f"Stopped by {name}", stopped_by=name)
    agent_service.stop_round(round_id)
    return round_view(db, round_id)


@router.get("/rounds", operation_id="list_rounds", dependencies=[Depends(signed_in)])
def list_rounds(db: DB) -> list[dict[str, Any]]:
    """List the rounds, newest first, with their stages, proposals and costs."""
    return round_views(
        db, all_rows(db, select(rounds).order_by(rounds.c.round_no.desc()))
    )


@router.get(
    "/improver/rounds/{round_id}",
    operation_id="get_round",
    dependencies=[Depends(agent_key)],
)
def get_round(round_id: str, db: DB) -> dict[str, Any]:
    """Get a round with its proposals, cost and the first evaluations it needs."""
    found = round_view(db, round_id)
    first = needs(db, current_version(db)["version"])
    return {**found, "first_evaluations": first}


@router.post(
    "/improver/rounds/{round_id}/heartbeat",
    operation_id="round_heartbeat",
    dependencies=[Depends(agent_key)],
)
def round_heartbeat(round_id: str, db: DB) -> dict[str, Any]:
    """Hear that the agent is still at work on an open round and its evaluation."""
    with db.begin():
        heard = db.execute(
            update(rounds)
            .where(rounds.c.round_id == round_id, rounds.c.status == "open")
            .values(heard_at=now())
        )
        if heard.rowcount == 0:
            require_open(find_round(db, round_id))
    return find_round(db, round_id)


@router.post(
    "/improver/rounds/{round_id}/model-calls",
    operation_id="record_improver_call",
    dependencies=[Depends(agent_key)],
)
def record_improver_call(round_id: str, body: ImproverCall, db: DB) -> dict[str, Any]:
    """Record one of the improver's model calls with its round: tokens and cost."""
    with db.begin():
        found = find_round(db, round_id)
        require_open(found)
        if found["stage"] == "first_evaluations":
            move(db, round_id, stage="improving")
        query = (
            insert(improver_calls)
            .values(round_id=round_id, **body.model_dump(), created_at=now())
            .returning(*improver_calls.c)
        )
        return dict(db.execute(query).mappings().one())


@router.post(
    "/improver/rounds/{round_id}/finish",
    operation_id="finish_round",
    dependencies=[Depends(agent_key)],
)
def finish_round(round_id: str, db: DB) -> dict[str, Any]:
    """Finish an open round once the improver has finished its work."""
    with db.begin():
        found = find_round(db, round_id)
        require_open(found)
        roll_back_unjudged(db, found, "its round finished before its evaluations")
        move(db, round_id, status="finished", stage="finished", finished_at=now())
    return round_view(db, round_id)


@router.post(
    "/improver/rounds/{round_id}/stop",
    operation_id="stop_working_round",
    dependencies=[Depends(agent_key)],
)
def stop_working_round(round_id: str, body: StopReason, db: DB) -> dict[str, Any]:
    """Stop a round its stretch of work left working, with its run, and why."""
    with db.begin():
        stop(db, find_round(db, round_id), body.reason, WORKING)
    return round_view(db, round_id)
