"""What a round of improvement spends, and what an evaluation may cost before it
runs."""

from typing import Any

from sqlalchemy import Connection, func, select

from backend.tables import grades, improver_calls, model_calls, runs


def spent(db: Connection, round_id: str) -> float:
    """What a round has spent: its improver's model calls, its evaluations' model
    calls and the judge's cost on them."""
    in_round = select(runs.c.run_id).where(runs.c.round_id == round_id)
    parts = [
        select(func.sum(improver_calls.c.cost)).where(
            improver_calls.c.round_id == round_id
        ),
        select(func.sum(model_calls.c.cost)).where(model_calls.c.run_id.in_(in_round)),
        select(func.sum(grades.c.cost)).where(grades.c.run_id.in_(in_round)),
    ]
    return sum(db.scalar(part) or 0.0 for part in parts)


def left(db: Connection, found: dict[str, Any]) -> float:
    """What's left of a round's spending limit."""
    return found["settings"]["round_spending_limit"] - spent(db, found["round_id"])


def cost_per_claim(db: Connection, model: str) -> float | None:
    """The highest cost per claim of any run on a model, over the claims its agents
    called the model for, or none before its first run."""
    per_run = (
        select(
            (
                func.sum(model_calls.c.cost)
                / func.count(model_calls.c.claim_id.distinct())
            ).label("cost_per_claim")
        )
        .join(runs, runs.c.run_id == model_calls.c.run_id)
        .where(runs.c.model == model)
        .group_by(runs.c.run_id)
        .subquery()
    )
    return db.scalar(select(func.max(per_run.c.cost_per_claim)))


def estimate(
    db: Connection,
    model: str,
    claims: int,
    models: dict[str, Any],
    current_model: str,
) -> float:
    """What an evaluation of `claims` claims on a model may cost: its claims times
    the model's highest cost per claim. For a model with no runs yet, the current
    model's, scaled by the larger of the ratios of their prices; $0 before any
    run."""
    seen = cost_per_claim(db, model)
    if seen is not None:
        return claims * seen
    current = cost_per_claim(db, current_model)
    if current is None:
        return 0.0
    price = models[model]["price_per_million_tokens"]
    current_price = models[current_model]["price_per_million_tokens"]
    ratio = max(price[side] / current_price[side] for side in ["input", "output"])
    return claims * current * ratio
