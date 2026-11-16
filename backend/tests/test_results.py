import itertools
import json

import pytest

from backend import judge
from backend.tests.conftest import jev
from backend.tests.test_evaluations import evals
from backend.tests.test_rounds import (
    HANDLERS,
    first_evaluations,
    improver,
    open_round,
)


@pytest.fixture
def results(client):
    open_round(client)
    first_evaluations(client, right=(20, 16, 16))
    return improver(client, "GET", "/results").json()


def test_the_improver_reads_the_current_versions_wrong_claims_beside_the_handlers(
    results,
):
    assert results["current_version"]["version"] == 1
    wrong = results["evaluation_set"]["wrong"]
    assert len(wrong) == 5
    handler = HANDLERS["evaluation"][wrong[0]["claim_id"]]
    assert wrong[0]["handler"] == {
        "decision": handler["decision"],
        "payout": handler["payout"],
        "reason": handler["reason"],
        "reference": handler["reference"],
    }
    assert wrong[0]["agent"]["reason"] == "R."
    assert wrong[0]["agent"]["section"] == "3"
    assert wrong[0]["judge"] == {
        "grade": 2.0,
        "letter": "B",
        "same_grounds": 0.9,
        "same_section": 0.8,
    }


def test_the_improver_reads_the_five_right_claims_with_the_lowest_grades(
    client, monkeypatch
):
    calls = itertools.count(1)
    probabilities = {"0": 0.1, "1": 0.2, "2": 0.6, "3": 0.1}

    def ask(state):
        return jev(next(calls) / 40, probabilities, 0.9, 0.8, 0.0001)

    monkeypatch.setattr(judge, "ask", ask)
    open_round(client)
    first_evaluations(client, right=(20, 16, 16))
    results = improver(client, "GET", "/results").json()
    weakest = results["evaluation_set"]["explained_least_well"]
    graded = client.get("/api/evaluations/v1-e").json()["claims"]
    lowest = sorted(c["grade"] for c in graded if c["right"])[:5]
    assert len(set(lowest)) == 5
    assert [c["judge"]["grade"] for c in weakest] == lowest
    assert all(c["handler"]["decision"] == c["agent"]["decision"] for c in weakest)


def test_the_improver_reads_the_rule_its_limits_and_the_scores_on_both_sets(
    results,
):
    assert results["scores"]["held_out"]["accuracy"] == pytest.approx(0.64)
    assert results["scores"]["evaluation"]["accuracy"] == pytest.approx(0.8)
    assert results["objectives"] == {"accuracy": 0.6, "grade": 1.0}
    assert results["noise"]["accuracy"] == 0.1
    assert results["tolerance"]["cost_per_claim"] == 1.0
    assert "held-out" in results["rule"]
    assert results["spending_limit_left"] == pytest.approx(0.5 - 75 * 0.0011)
    assert "openai/gpt-6-luna" in results["models_allowed"]
    assert results["earlier_rounds"] == []


def test_the_improver_sees_nothing_of_the_held_out_claims_but_their_scores(results):
    text = json.dumps(results)
    shared = {d["reference"] for d in evals("decisions.json")}
    for handler in evals("held_out_decisions.json"):
        assert handler["claim_id"] not in text
        assert handler["reason"] not in text
        if handler["reference"] not in shared:
            assert handler["reference"] not in text
