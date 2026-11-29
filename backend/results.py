"""What the improver reads (`read_results`): the current version, its scores on
both sets, and its mistakes and weakest explanations on the evaluation set beside
the handlers' decisions. From the held-out set, the scores alone."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import Connection, Select, select

from backend.auth import agent_key
from backend.db import DB, all_rows, first_row
from backend.evaluations import EVALUATIONS, version_scores
from backend.round_state import find_round
from backend.rounds import COUNTED
from backend.scores import RULE, Answer, agents_answer, is_right
from backend.spending import left
from backend.tables import (
    claims,
    configuration_versions,
    decisions,
    grades,
    handler_decisions,
    rounds,
    run_claims,
    runs,
)
from backend.versions import current_version

router = APIRouter(prefix="/api", dependencies=[Depends(agent_key)])

WEAKEST = 5
"""How many right claims with the lowest grades the improver reads."""


def beside_handler(run_id: str) -> Select[*tuple[Any, ...]]:
    """An evaluation's copies, each with the agent's answer beside the handler's
    decision and the judge's grade."""
    return (
        select(
            claims.c.copy_of.label("claim_id"),
            handler_decisions.c.decision.label("handler_decision"),
            handler_decisions.c.payout.label("handler_payout"),
            handler_decisions.c.reason.label("handler_reason"),
            handler_decisions.c.reference,
            decisions.c.decision,
            decisions.c.payout,
            decisions.c.reason,
            decisions.c.section,
            grades.c.grade,
            grades.c.letter,
            grades.c.same_grounds,
            grades.c.same_section,
        )
        .join_from(run_claims, claims)
        .join(handler_decisions, handler_decisions.c.claim_id == claims.c.copy_of)
        .outerjoin(decisions, decisions.c.claim_id == claims.c.claim_id)
        .outerjoin(grades, grades.c.claim_id == claims.c.claim_id)
        .where(run_claims.c.run_id == run_id)
        .order_by(run_claims.c.position)
    )


def copy_view(copy: dict[str, Any]) -> dict[str, Any]:
    """A copy as the improver reads it."""
    return {
        "claim_id": copy["claim_id"],
        "handler": {
            "decision": copy["handler_decision"],
            "payout": copy["handler_payout"],
            "reason": copy["handler_reason"],
            "reference": copy["reference"],
        },
        "agent": {k: copy[k] for k in ["decision", "payout", "reason", "section"]},
        "judge": {
            k: copy[k] for k in ["grade", "letter", "same_grounds", "same_section"]
        },
    }


def right(copy: dict[str, Any]) -> bool:
    """Whether the agent's answer on a copy matches the handler's decision."""
    handler: Answer = {
        "decision": copy["handler_decision"],
        "payout": copy["handler_payout"],
    }
    return is_right(agents_answer(copy["decision"], copy["payout"]), handler)


def mistakes(db: Connection, version: int) -> dict[str, list[dict[str, Any]]]:
    """From a version's latest evaluation on the evaluation set, the claims it got
    wrong and the right ones with the lowest grades."""
    latest = first_row(
        db,
        EVALUATIONS.where(
            COUNTED, runs.c.version == version, runs.c.eval_set == "evaluation"
        ),
    )
    copies = all_rows(db, beside_handler(latest["run_id"])) if latest else []
    graded = [c for c in copies if right(c) and c["grade"] is not None]
    weakest = sorted(graded, key=lambda copy: copy["grade"])[:WEAKEST]
    return {
        "wrong": [copy_view(c) for c in copies if not right(c)],
        "explained_least_well": [copy_view(c) for c in weakest],
    }


def earlier_rounds(db: Connection, round_no: int) -> list[dict[str, Any]]:
    """The rounds before this one that came to a verdict, with the version each
    tried."""
    query = (
        select(
            rounds.c.round_no,
            rounds.c.recipe_version,
            rounds.c.version,
            configuration_versions.c.model,
            configuration_versions.c.reasoning_effort,
            rounds.c.reason,
            rounds.c.verdict,
            rounds.c.why,
            rounds.c.held_out_before,
            rounds.c.held_out_after,
        )
        .join(
            configuration_versions,
            configuration_versions.c.version == rounds.c.version,
        )
        .where(rounds.c.round_no < round_no, rounds.c.verdict.is_not(None))
        .order_by(rounds.c.round_no)
    )
    return all_rows(db, query)


@router.get("/improver/rounds/{round_id}/results", operation_id="get_results")
def get_results(round_id: str, db: DB) -> dict[str, Any]:
    """Get what the improver reads of the current version, the rule and its limits."""
    found = find_round(db, round_id)
    settings = found["settings"]
    current = current_version(db)
    return {
        "current_version": current,
        "scores": version_scores(db, [current["version"]])[current["version"]],
        "evaluation_set": mistakes(db, current["version"]),
        "earlier_rounds": earlier_rounds(db, found["round_no"]),
        "objectives": settings["objectives"],
        "noise": settings["noise"],
        "tolerance": settings["tolerance"],
        "rule": RULE,
        "spending_limit_left": left(db, found),
        "models_allowed": settings["models_allowed"],
    }
