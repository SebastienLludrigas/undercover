"""The three success criteria we agreed, worked out in code from our records: the
table of each criterion with its target, its figure and whether it's met, and the
line on whether all three are. The model writes none of it."""

from dataclasses import dataclass
from typing import Any

STRAIGHT_THROUGH = 0.7
"""The share of claims handled straight through we agreed, on the held-out set."""


@dataclass
class Criterion:
    """A row of the table. `met` is None when there's no figure, and `since`
    says why a criterion is met when it has nothing to count."""

    name: str
    target: str
    figure: str
    met: bool | None
    since: str = ""


def percent(share: float) -> str:
    """A share as a percentage, to one decimal place."""
    return f"{share:.1%}"


def at_least(
    name: str, target: str, share: float | None, floor: float, why: str
) -> Criterion:
    """A criterion met by a share at or above its floor, or with no figure and why."""
    if share is None:
        return Criterion(name, target, f"No figure: {why}", None)
    return Criterion(name, target, percent(share), share >= floor)


def straight_through(share: float | None, why: str) -> Criterion:
    """At least 70% of claims handled straight through."""
    target = f"At least {percent(STRAIGHT_THROUGH)}"
    return at_least("Straight through", target, share, STRAIGHT_THROUGH, why)


def accuracy(share: float | None, objective: float, why: str) -> Criterion:
    """Accuracy at or above our objective in Settings."""
    target = f"At least {percent(objective)}, our objective in Settings"
    return at_least("Accuracy", target, share, objective, why)


def over_limit(payouts: dict[str, Any]) -> Criterion:
    """Every payout over the approval limit signed off by a handler, from the app's
    two counts, with today's limit in the target."""
    limit = f"${payouts['approval_limit']:,.2f}"
    target = f"Every payout over the approval limit ({limit} today) signed off"
    over, signed_off = payouts["over_limit"], payouts["signed_off"]
    if over == 0:
        since = "since none has been paid over the limit yet"
        return Criterion("Over the limit", target, "None paid over it", True, since)
    figure = f"{signed_off} of {over} signed off"
    return Criterion("Over the limit", target, figure, signed_off == over)


def met_cell(criterion: Criterion) -> str:
    """Whether a criterion is met, in a word, with why when it has nothing to count."""
    if criterion.met is None:
        return "Unknown"
    said = "Yes" if criterion.met else "No"
    return f"{said}, {criterion.since}" if criterion.since else said


def joined(names: list[str]) -> str:
    """Names in a sentence: "a", "a and b", "a, b and c"."""
    named = [name.lower() for name in names]
    return named[0] if len(named) == 1 else f"{', '.join(named[:-1])} and {named[-1]}"


def verdict(rows: list[Criterion]) -> str:
    """The line on whether all three criteria are met."""
    missed = [row.name for row in rows if row.met is False]
    unknown = [row.name for row in rows if row.met is None]
    if missed:
        verb = "isn't" if len(missed) == 1 else "aren't"
        return (
            "We're not meeting all three success criteria: "
            f"{joined(missed)} {verb} met."
        )
    if unknown:
        return (
            "We can't tell yet whether we're meeting all three success criteria: "
            f"there's no figure for {joined(unknown)}."
        )
    return "We're meeting all three success criteria."


def table(rows: list[Criterion]) -> str:
    """The criteria as a markdown table."""
    lines = ["| Criterion | Target | Figure | Met |", "|---|---|---|---|"]
    for row in rows:
        lines.append(f"| {row.name} | {row.target} | {row.figure} | {met_cell(row)} |")
    return "\n".join(lines)


def report(
    measures: dict[str, float] | None,
    why: str,
    objective: float,
    payouts: dict[str, Any],
) -> str:
    """The answer on the success criteria: the table and its line. `measures` are
    the evaluation's straight through and accuracy, or None with why there are
    none; `objective` is the accuracy objective in Settings, and `payouts` the app's
    count of payouts over the limit and those signed off."""
    found = measures or {}
    rows = [
        straight_through(found.get("straight_through"), why),
        accuracy(found.get("accuracy"), objective, why),
        over_limit(payouts),
    ]
    return f"{table(rows)}\n\n{verdict(rows)}"
