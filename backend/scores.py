"""The lab's measures of an evaluation: how each of the agent's answers compares
with the handler's decision, and how a set of answers scores. Pure functions."""

from typing import TypedDict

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
