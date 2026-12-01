"""Evaluations: runs of the claim agents on copies of a labelled set's claims, kept
apart from the queue, and scored against the handlers' decisions. The answer key
stays here: no claim operation reads it."""

import os
import uuid
from functools import partial
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, Select, insert, select

from backend import agent_service
from backend.agent_work import take_turn
from backend.auth import agent_key, signed_in
from backend.db import DB, all_rows, now
from backend.invocations import hand_over
from backend.models import NewEvaluation, OpenEvaluation, StartEvaluation
from backend.round_state import find_round, move, require_open
from backend.rounds import COUNTED, NEEDED
from backend.runs import RUN, full_run, stop_running, with_claims
from backend.scores import (
    Answer,
    agents_answer,
    average,
    is_right,
    mistake_cost,
    quality,
)
from backend.spending import estimate, left
from backend.tables import (
    claims,
    grades,
    handler_decisions,
    held_out_claims,
    run_claims,
    runs,
)
from backend.versions import current_version, find_version, model_settings

router = APIRouter(prefix="/api")

RECORD = [column.name for column in held_out_claims.c]
"""The columns of a claim's record, which a copy takes."""

EVALUATIONS = (
    select(*RUN).where(runs.c.kind == "evaluation").order_by(runs.c.run_no.desc())
)
"""The evaluations, newest first."""


def originals(db: Connection, eval_set: str, tiny: bool) -> list[dict[str, Any]]:
    """The records of a set's claims, all of them or its tiny ones, oldest submitted
    first: the queue's for the evaluation set, and the held-out claims otherwise."""
    source = claims if eval_set == "evaluation" else held_out_claims
    chosen = select(handler_decisions.c.claim_id).where(
        handler_decisions.c.eval_set == eval_set
    )
    if tiny:
        chosen = chosen.where(handler_decisions.c.tiny)
    query = (
        select(*[source.c[name] for name in RECORD])
        .where(source.c.claim_id.in_(chosen))
        .order_by(source.c.submitted_on, source.c.claim_id)
    )
    return all_rows(db, query)


@router.post(
    "/evaluations",
    operation_id="start_evaluation",
    status_code=202,
    dependencies=[Depends(signed_in)],
)
def start_evaluation(body: StartEvaluation, db: DB) -> dict[str, str]:
    """Start an evaluation of a set, and hand it over to the agent."""
    run_id = str(uuid.uuid4())
    with db.begin():
        take_turn(db)
        version = current_version(db)
        model, reasoning_effort = model_settings(version)
        evaluation = NewEvaluation(
            run_id=run_id,
            model=model,
            reasoning_effort=reasoning_effort,
            version=version["version"],
            **body.model_dump(),
        )
        create_evaluation(db, evaluation, None)
    hand_over(
        db,
        partial(agent_service.work_run, run_id),
        partial(stop_running, db, run_id),
    )
    return {"run_id": run_id}


def in_round(db: Connection, body: NewEvaluation, round_id: str, count: int) -> None:
    """Check that an evaluation of `count` claims in a round may run: its round
    open, and its estimate within what's left of the round's spending limit. An
    evaluation of the version the round tries moves the round to evaluating."""
    found = find_round(db, round_id)
    require_open(found)
    current = os.getenv("MODEL_NAME") or current_version(db)["model"]
    models = found["settings"]["models_allowed"]
    cost = estimate(db, body.model, count, models, current)
    remaining = left(db, found)
    if cost > remaining:
        raise HTTPException(
            409,
            f"Round {found['round_no']} can't afford the evaluation: it could cost "
            f"about ${cost:.2f} and ${remaining:.2f} of its spending limit is left",
        )
    if body.version == found["version"]:
        move(db, found["round_id"], stage="evaluating")


@router.post(
    "/runs/evaluations",
    operation_id="open_evaluation",
    dependencies=[Depends(agent_key)],
)
def open_evaluation(body: OpenEvaluation, db: DB) -> dict[str, Any]:
    """Open a running evaluation of a version in its round, with its copies."""
    with db.begin():
        create_evaluation(db, body, body.round_id)
    return full_run(db, body.run_id)


def create_evaluation(
    db: Connection, body: NewEvaluation, round_id: str | None
) -> None:
    """Create a running evaluation of a version, in a round or none, with a copy
    of each of its claims, as heard from now."""
    find_version(db, body.version)
    records = originals(db, body.eval_set, body.tiny)
    if round_id is not None:
        in_round(db, body, round_id, len(records))
    started = now()
    opened = insert(runs).values(
        {
            **body.model_dump(),
            "round_id": round_id,
            "kind": "evaluation",
            "status": "running",
            "started_at": started,
            "heard_at": started,
        }
    )
    run_no = db.execute(opened.returning(runs.c.run_no)).scalar_one()
    copies = [
        {
            **record,
            "claim_id": f"{record['claim_id']}-E{run_no}",
            "copy_of": record["claim_id"],
            "status": "waiting",
            "thread_id": None,
            "run_id": None,
            "attempts": 0,
        }
        for record in records
    ]
    db.execute(insert(claims), copies)
    db.execute(
        insert(run_claims),
        [
            {"run_id": body.run_id, "claim_id": copy["claim_id"], "position": n}
            for n, copy in enumerate(copies)
        ],
    )


def answer_key(run_ids: list[str]) -> Select[*tuple[Any, ...]]:
    """The evaluations' copies, each with the handler's decision and payout, and
    the judge's grade once it has one."""
    return (
        select(
            claims.c.claim_id,
            claims.c.copy_of,
            handler_decisions.c.decision.label("handler_decision"),
            handler_decisions.c.payout.label("handler_payout"),
            grades.c.grade,
            grades.c.letter,
            grades.c.same_grounds,
            grades.c.same_section,
            grades.c.cost.label("judge_cost"),
        )
        .join_from(run_claims, claims)
        .join(handler_decisions, handler_decisions.c.claim_id == claims.c.copy_of)
        .outerjoin(grades, grades.c.claim_id == claims.c.claim_id)
        .where(run_claims.c.run_id.in_(run_ids))
    )


def answers(copy: dict[str, Any]) -> tuple[Answer, Answer]:
    """The agent's answer on a copy, and the handler's."""
    handler: Answer = {
        "decision": copy["handler_decision"],
        "payout": copy["handler_payout"],
    }
    return agents_answer(copy["decision"], copy["payout"]), handler


def scored(run: dict[str, Any], key: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Return the evaluation with its scores against the answer key, and each copy
    with the handler's decision beside the agent's, whether it's right, its
    mistake cost and the judge's grade. The run's grade is the average of its
    graded copies, and the judge's cost is kept apart from the claim agents'."""
    copies = [{**claim, **key[claim["claim_id"]]} for claim in run["claims"]]
    pairs = [answers(copy) for copy in copies]
    graded = [copy["grade"] for copy in copies if copy["grade"] is not None]
    scores = {
        **quality(pairs),
        "cost_per_claim": run["cost"] / len(copies),
        "seconds_per_claim": sum(copy["seconds"] for copy in copies) / len(copies),
        "seconds": run["seconds"],
        "grade": sum(graded) / len(graded) if graded else None,
        "judge_cost": sum(copy["judge_cost"] or 0 for copy in copies),
    }
    copies = [
        {**copy, "right": is_right(*pair), "mistake_cost": mistake_cost(*pair)}
        for copy, pair in zip(copies, pairs, strict=True)
    ]
    return {**run, "claims": copies, "scores": scores}


def scored_evaluations(
    db: Connection, found: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Score the evaluations found, in the same few queries however many there
    are."""
    run_ids = [run["run_id"] for run in found]
    key = {row["claim_id"]: row for row in all_rows(db, answer_key(run_ids))}
    return [scored(run, key) for run in with_claims(db, found)]


def version_scores(
    db: Connection, versions: list[int]
) -> dict[int, dict[str, dict[str, Any] | None]]:
    """Each version's scores on each set: the averages over the evaluations they
    count, or none before the first."""
    found = all_rows(db, EVALUATIONS.where(COUNTED, runs.c.version.in_(versions)))
    evaluated = scored_evaluations(db, found)
    scores: dict[int, dict[str, dict[str, Any] | None]] = {}
    for version in versions:
        scores[version] = {}
        for eval_set in NEEDED:
            on_set = [
                run["scores"]
                for run in evaluated
                if (run["version"], run["eval_set"]) == (version, eval_set)
            ]
            scores[version][eval_set] = average(on_set) if on_set else None
    return scores


@router.get(
    "/evaluations", operation_id="list_evaluations", dependencies=[Depends(signed_in)]
)
def list_evaluations(db: DB) -> list[dict[str, Any]]:
    """List the evaluations, newest first, each with its scores."""
    found = scored_evaluations(db, all_rows(db, EVALUATIONS))
    return [{k: v for k, v in run.items() if k != "claims"} for run in found]


@router.get(
    "/evaluations/{run_id}",
    operation_id="get_evaluation",
    dependencies=[Depends(signed_in)],
)
def get_evaluation(run_id: str, db: DB) -> dict[str, Any]:
    """Get an evaluation's scores, and each copy beside the handler's decision."""
    found = all_rows(db, EVALUATIONS.where(runs.c.run_id == run_id))
    if not found:
        raise HTTPException(404, f"Evaluation {run_id} not found")
    return scored_evaluations(db, found)[0]
