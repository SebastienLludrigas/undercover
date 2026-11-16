import pytest
from sqlalchemy import update

from backend import spending
from backend.db import engine
from backend.tables import runs
from backend.tests.test_rounds import (
    current,
    decide,
    first_evaluations,
    improver,
    open_round,
    propose,
    run_evaluation,
    version_status,
)

LUNA = "openai/gpt-6-luna"
LITE = "google/gemini-3.5-flash-lite"
MODELS = {
    LUNA: {"price_per_million_tokens": {"input": 0.1, "output": 0.5}},
    LITE: {"price_per_million_tokens": {"input": 0.3, "output": 2.5}},
}


def estimate(model):
    with engine().connect() as db:
        return spending.estimate(db, model, 25, MODELS, LUNA)


def test_an_evaluation_costs_its_claims_times_the_highest_cost_per_claim(client):
    open_round(client)
    run_evaluation(client, "a", "evaluation", cost=0.002)
    run_evaluation(client, "b", "held_out", cost=0.003)
    assert estimate(LUNA) == pytest.approx(25 * 0.003)


def test_a_model_with_no_runs_scales_the_current_models_by_the_larger_ratio(client):
    open_round(client)
    run_evaluation(client, "a", "evaluation", cost=0.002)
    assert estimate(LITE) == pytest.approx(25 * 0.002 * 2.5 / 0.5)


def test_nothing_is_estimated_before_any_run(client):
    assert estimate(LITE) == 0


def test_a_round_spends_on_the_improver_its_evaluations_and_the_judge(client):
    open_round(client)
    run_evaluation(client, "a", "evaluation", cost=0.002)
    run_evaluation(client, "board", "evaluation", cost=0.002, round_id=None)
    call = {"model": LUNA, "prompt_tokens": 10, "completion_tokens": 5, "cost": 0.03}
    improver(client, "POST", "/model-calls", json=call)
    with engine().connect() as db:
        spent = spending.spent(db, "round-1")
    assert spent == pytest.approx(25 * 0.002 + 25 * 0.0001 + 0.03)


def test_an_evaluation_over_whats_left_of_the_round_is_refused(client):
    open_round(client)
    run_evaluation(client, "v1-e", "evaluation", cost=0.008)
    run_evaluation(client, "v1-h1", "held_out", cost=0.008)
    refused = run_evaluation(client, "v1-h2", "held_out")
    assert refused.status_code == 409
    assert "Round 1 can't afford the evaluation" in refused.json()["detail"]


def test_a_round_that_has_spent_its_limit_starts_no_more_claims(client):
    open_round(client)
    run = run_evaluation(client, "v1-e", "evaluation", cost=0.3).json()
    found = client.get("/api/runs/v1-e").json()
    statuses = [c["status"] for c in found["claims"]]
    assert statuses.count("waiting") == 23
    assert found["status"] == "stopped"
    waiting = next(c["claim_id"] for c in found["claims"] if c["status"] == "waiting")
    body = {"thread_id": "t-late", "run_id": run["run_id"]}
    refused = client.post(f"/api/claims/{waiting}/start", json=body)
    assert refused.status_code == 409
    assert refused.json() == {"detail": "Round 1 has spent its spending limit"}


def test_a_version_is_rolled_back_when_the_current_versions_evaluations_didnt_finish(
    client,
):
    open_round(client)
    first_evaluations(client, right=(20, 16, 16), cost=0.004)
    with engine().begin() as db:
        db.execute(
            update(runs).where(runs.c.run_id == "v1-h2").values(status="stopped")
        )
    decide(client, propose(client)["proposal_id"])
    for run_id, eval_set in [
        ("e", "evaluation"),
        ("h1", "held_out"),
        ("h2", "held_out"),
    ]:
        run_evaluation(client, f"v2-{run_id}", eval_set, version=2, cost=0.001)
    verdict = improver(client, "POST", "/verdict").json()
    assert (verdict["verdict"], verdict["why"]) == (
        "rolled_back",
        "the current version's evaluations didn't all finish",
    )


def test_a_version_the_round_cant_afford_to_evaluate_is_rolled_back(client):
    open_round(client)
    first_evaluations(client, cost=0.005)
    decide(client, propose(client)["proposal_id"])
    refused = run_evaluation(client, "v2-e", "evaluation", version=2)
    assert refused.status_code == 409
    verdict = improver(client, "POST", "/verdict").json()
    assert (verdict["verdict"], verdict["why"]) == (
        "rolled_back",
        "its evaluations didn't all finish",
    )
    assert version_status(2) == "rolled_back"
    assert current(client) == 1
