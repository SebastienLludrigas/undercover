"""The lab's measures of an evaluation: how each of the agent's answers compares
with the handler's decision, how a set of answers scores, and the rule that keeps or
rolls back a new version. Pure functions."""

from typing import Any, TypedDict

WRONGFUL_DECLINE = 1500.0
NEEDLESS_REFERRAL = 50.0


class Answer(TypedDict):
    """A decision on a claim and its payout."""

    decision: str
    payout: float


def agents_answer(decision: str | None, payout: float | None) -> Answer:
    """The agent's answer on a copy: its decision and payout, or a referral of $0
    when it has none."""
    return {"decision": decision or "refer", "payout": payout or 0.0}


def is_right(agent: Answer, handler: Answer) -> bool:
    """The decision matches the handler's and the payout is within a dollar."""
    same = agent["decision"] == handler["decision"]
    return same and abs(agent["payout"] - handler["payout"]) <= 1


def mistake_cost(agent: Answer, handler: Answer) -> float:
    """What the agent's answer costs UnderCover against the handler's decision: the
    difference on a right approval, $1,500 for a wrongful decline, the payout for a
    wrongful approval and $50 for a needless referral."""
    if agent["decision"] == handler["decision"]:
        if agent["decision"] == "approve":
            return abs(agent["payout"] - handler["payout"])
        return 0.0
    if agent["decision"] == "decline":
        return WRONGFUL_DECLINE
    if agent["decision"] == "approve":
        return agent["payout"]
    return NEEDLESS_REFERRAL


def quality(pairs: list[tuple[Answer, Answer]]) -> dict[str, float]:
    """Score the agent's answers, each paired with the handler's decision."""
    count = len(pairs)
    return {
        "decision_accuracy": sum(a["decision"] == h["decision"] for a, h in pairs)
        / count,
        "accuracy": sum(is_right(a, h) for a, h in pairs) / count,
        "cost_of_mistakes": sum(mistake_cost(a, h) for a, h in pairs),
        "straight_through": sum(a["decision"] != "refer" for a, _ in pairs) / count,
    }


DIFFERENCES = ["accuracy", "grade"]
"""Measures compared as a difference from the old value."""

FRACTIONS = ["cost_per_claim", "seconds_per_claim"]
"""Measures compared as a fraction of the old value, where less is better."""

RULE = (
    "A new version is kept when its held-out scores meet the objectives, at least "
    "one measure improves by more than its noise and none gets worse by more than "
    "its tolerance. Accuracy and the grade are compared as differences, cost and "
    "time as fractions of the old value. A version with no grade is rolled back."
)


def average(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Average each measure over a version's runs on a set, leaving out the runs
    without it, such as a run with no graded claims: none when no run has it."""
    averaged: dict[str, Any] = {}
    for name in runs[0]:
        values = [run[name] for run in runs if run[name] is not None]
        averaged[name] = sum(values) / len(values) if values else None
    return averaged


def compare(
    new: dict[str, Any], old: dict[str, Any], settings: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Which measures got better by more than their noise, and which got worse by
    more than their tolerance. The grade counts only when both have one."""
    noise, tolerance = settings["noise"], settings["tolerance"]
    better, worse = [], []
    for name in DIFFERENCES:
        if new[name] is None or old[name] is None:
            continue
        if new[name] > old[name] + noise[name]:
            better.append(name)
        if new[name] < old[name] - tolerance[name]:
            worse.append(name)
    for name in FRACTIONS:
        if new[name] < old[name] * (1 - noise[name]):
            better.append(name)
        if new[name] > old[name] * (1 + tolerance[name]):
            worse.append(name)
    return better, worse


def keep_or_roll_back(
    new: dict[str, Any], old: dict[str, Any], settings: dict[str, Any]
) -> tuple[bool, str]:
    """Decide whether to keep a new version from its held-out scores and the
    current version's, by the rule, and say why."""
    if new["grade"] is None:
        return False, "it has no grade"
    objectives = settings["objectives"]
    missed = [name for name, floor in objectives.items() if new[name] < floor]
    better, worse = compare(new, old, settings)
    if missed:
        return False, f"it missed the objectives on {', '.join(missed)}"
    if worse:
        return False, f"{', '.join(worse)} got worse"
    if not better:
        return False, "no score improved by more than the noise"
    return True, f"{', '.join(better)} improved"
