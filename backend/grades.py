"""The judge's grades on an evaluation's copies, worked out in parallel as the
evaluation finishes and kept in `grades`. The handlers' reasons stay in the
backend: only the judge reads them."""

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
from openrouter.errors import NoResponseError, OpenRouterError
from sqlalchemy import Connection, Select, insert, select

from backend import judge
from backend.db import all_rows
from backend.tables import claims, decisions, grades, handler_decisions, run_claims

AT_ONCE = 25
"""Calls to the judge at once: every copy of an evaluation of up to 25 claims."""

UNANSWERED = (httpx.HTTPError, OpenRouterError, NoResponseError, judge.NoLetter)
"""What a call the judge couldn't answer raises: a timeout, no connection, an
error response, or an answer with no letter."""

NOT_GRADED = dict.fromkeys(["grade", "letter", "same_grounds", "same_section", "cost"])
UNDECIDED = {
    "grade": 0.0,
    "letter": "F",
    "same_grounds": 0.0,
    "same_section": 0.0,
    "cost": 0.0,
}


def copies_to_grade(run_id: str) -> Select[*tuple[Any, ...]]:
    """An evaluation's copies, each with the agent's decision, if any, beside the
    handler's decision, reason and reference."""
    return (
        select(
            claims.c.claim_id,
            decisions.c.decision,
            decisions.c.reason,
            decisions.c.section,
            handler_decisions.c.decision.label("handler_decision"),
            handler_decisions.c.reason.label("handler_reason"),
            handler_decisions.c.reference,
        )
        .join_from(run_claims, claims)
        .join(handler_decisions, handler_decisions.c.claim_id == claims.c.copy_of)
        .outerjoin(decisions, decisions.c.claim_id == claims.c.claim_id)
        .where(run_claims.c.run_id == run_id)
    )


def state(copy: dict[str, Any]) -> dict[str, Any]:
    """What the judge reads: the handler's decision beside the agent's."""
    return {
        "handler": {
            "decision": copy["handler_decision"],
            "reason": copy["handler_reason"],
            "reference": copy["reference"],
        },
        "agent": {
            "decision": copy["decision"],
            "reason": copy["reason"],
            "section": copy["section"],
        },
    }


def grade_copy(copy: dict[str, Any]) -> dict[str, Any]:
    """Grade one copy: not graded with MODEL_NAME set, with no OPENROUTER_API_KEY
    or when the judge can't answer, and an F with no call when the agent didn't
    decide."""
    if os.getenv("MODEL_NAME") or not os.getenv("OPENROUTER_API_KEY"):
        return NOT_GRADED
    if copy["decision"] is None:
        return UNDECIDED
    try:
        return judge.grade(state(copy))
    except UNANSWERED:
        return NOT_GRADED


def grade_evaluation(db: Connection, run_id: str) -> None:
    """Grade an evaluation's copies at once and keep their grades."""
    with db.begin():
        copies = all_rows(db, copies_to_grade(run_id))
    with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
        found = list(pool.map(grade_copy, copies))
    rows = [
        {"claim_id": copy["claim_id"], "run_id": run_id, **graded}
        for copy, graded in zip(copies, found, strict=True)
    ]
    with db.begin():
        db.execute(insert(grades), rows)
