"""Evaluations: runs of the claim agents on copies of a labelled set's claims, kept
apart from the queue. The handlers' decisions stay in the answer key, which no claim
operation reads."""

from typing import Any

from fastapi import APIRouter
from sqlalchemy import Connection, insert, select

from backend import agent_service
from backend.db import DB, all_rows, now
from backend.models import OpenEvaluation, StartEvaluation
from backend.runs import full_run
from backend.tables import claims, handler_decisions, held_out_claims, run_claims, runs

router = APIRouter(prefix="/api")

RECORD = [column.name for column in held_out_claims.c]
"""The columns of a claim's record, which a copy takes."""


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


@router.post("/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(body: StartEvaluation) -> dict[str, Any]:
    """Ask the agent's service to start an evaluation of a set with N claim agents."""
    return agent_service.start_evaluation(body.n, body.eval_set, body.tiny)


@router.post("/runs/evaluations", operation_id="open_evaluation")
def open_evaluation(body: OpenEvaluation, db: DB) -> dict[str, Any]:
    """Open a running evaluation with a waiting copy of each of its set's claims."""
    with db.begin():
        opened = insert(runs).values(
            **body.model_dump(), kind="evaluation", status="running", started_at=now()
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
            for record in originals(db, body.eval_set, body.tiny)
        ]
        db.execute(insert(claims), copies)
        db.execute(
            insert(run_claims),
            [
                {"run_id": body.run_id, "claim_id": copy["claim_id"], "position": n}
                for n, copy in enumerate(copies)
            ],
        )
    return full_run(db, body.run_id)
