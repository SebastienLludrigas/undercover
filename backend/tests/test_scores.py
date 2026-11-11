import pytest

from backend import scores


def answer(decision: str, payout: float = 0.0) -> scores.Answer:
    return {"decision": decision, "payout": payout}


@pytest.mark.parametrize(
    ("agent", "handler", "cost"),
    [
        (answer("decline"), answer("approve", 420.0), 1500.0),
        (answer("decline"), answer("refer"), 1500.0),
        (answer("approve", 300.0), answer("decline"), 300.0),
        (answer("approve", 300.0), answer("refer"), 300.0),
        (answer("refer"), answer("approve", 420.0), 50.0),
        (answer("refer"), answer("decline"), 50.0),
        (answer("approve", 400.0), answer("approve", 420.0), 20.0),
        (answer("approve", 420.0), answer("approve", 420.0), 0.0),
        (answer("decline"), answer("decline"), 0.0),
        (answer("refer"), answer("refer"), 0.0),
    ],
)
def test_mistake_cost(agent, handler, cost):
    assert scores.mistake_cost(agent, handler) == cost


def test_a_payout_within_a_dollar_is_right():
    handler = answer("approve", 420.0)
    assert scores.is_right(answer("approve", 420.99), handler)
    assert scores.is_right(answer("approve", 419.0), handler)
    assert not scores.is_right(answer("approve", 421.5), handler)
    assert not scores.is_right(answer("refer"), handler)


def test_no_decision_counts_as_a_referral():
    assert scores.agents_answer(None, None) == answer("refer")
    assert scores.agents_answer("approve", 420.0) == answer("approve", 420.0)


def test_quality_of_a_set_of_answers():
    pairs = [
        (answer("approve", 52.0), answer("approve", 50.0)),
        (answer("decline"), answer("decline")),
        (answer("approve", 100.0), answer("refer")),
        (answer("refer"), answer("approve", 240.0)),
        (answer("decline"), answer("approve", 825.0)),
    ]
    assert scores.quality(pairs) == {
        "decision_accuracy": 0.4,
        "accuracy": 0.2,
        "cost_of_mistakes": 1652.0,
        "straight_through": 0.8,
    }
