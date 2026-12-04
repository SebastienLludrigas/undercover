import time

import httpx
import pytest
from sqlalchemy import update

from backend import judge
from backend.db import engine
from backend.tables import runs
from backend.tests.conftest import B, jev
from backend.tests.test_evaluations import (
    TINY,
    evals,
    open_evaluation,
    play_out,
    tiny_evaluation_played_out,
)


def evaluation(client):
    return client.get("/api/evaluations/eval-1").json()


def graded(found):
    """Each copy's grade, letter and two checks."""
    keys = ["grade", "letter", "same_grounds", "same_section"]
    return {c["claim_id"]: tuple(c[k] for k in keys) for c in found["claims"]}


def decide_all(client, claim_ids):
    for claim_id in claim_ids:
        play_out(client, claim_id, ("refer", 0.0), 0.01, 1.0)


def test_the_judge_reads_the_handlers_reason_beside_the_agents(
    client, monkeypatch, judge_calls
):
    tiny_evaluation_played_out(client, monkeypatch)
    handler = next(d for d in evals("decisions.json") if d["claim_id"] == "CLM-1007")
    assert {
        "handler": {
            "decision": "approve",
            "reason": handler["reason"],
            "reference": handler["reference"],
        },
        "agent": {"decision": "approve", "reason": "R.", "section": "3"},
    } in judge_calls


def test_each_copy_is_graded_and_the_run_has_the_average(
    client, monkeypatch, judge_calls
):
    tiny_evaluation_played_out(client, monkeypatch)
    found = evaluation(client)
    assert len(judge_calls) == 4
    assert graded(found)["CLM-1007-E1"] == (2.0, "B", 0.9, 0.8)
    assert found["scores"]["grade"] == pytest.approx((4 * 2.0 + 0) / 5)


def test_an_undecided_copy_gets_an_f_without_a_call_to_the_judge(
    client, monkeypatch, judge_calls
):
    tiny_evaluation_played_out(client, monkeypatch)
    assert graded(evaluation(client))["CLM-1020-E1"] == (0.0, "F", 0.0, 0.0)
    assert all(state["agent"]["decision"] for state in judge_calls)


def test_a_copy_the_judge_times_out_on_is_left_out_of_the_average(client, monkeypatch):
    def ask(state):
        if state["handler"]["decision"] == "decline":
            raise httpx.ReadTimeout("Jev took too long")
        return B

    monkeypatch.setattr(judge, "ask", ask)
    tiny_evaluation_played_out(client, monkeypatch)
    found = evaluation(client)
    assert graded(found)["CLM-1015-E1"] == (None, None, None, None)
    assert found["scores"]["grade"] == pytest.approx((3 * 2.0 + 0) / 4)


def test_a_copy_jev_gives_no_probabilities_for_is_not_graded(client, monkeypatch):
    no_letter = jev(2.0, None, 0.9, 0.8, 0.0001)
    monkeypatch.setattr(judge, "ask", lambda _: no_letter)
    tiny_evaluation_played_out(client, monkeypatch)
    found = evaluation(client)
    assert found["status"] == "finished"
    assert graded(found)["CLM-1007-E1"] == (None, None, None, None)


def test_an_evaluation_stopped_while_it_is_graded_stays_stopped(client, monkeypatch):
    def stopped_meanwhile(_):
        with engine().begin() as db:
            db.execute(update(runs).values(status="stopped"))
        return B

    monkeypatch.setattr(judge, "ask", stopped_meanwhile)
    tiny_evaluation_played_out(client, monkeypatch)
    assert evaluation(client)["status"] == "stopped"


def test_a_run_with_no_graded_copies_has_no_grade(client, monkeypatch):
    def ask(_):
        raise httpx.ConnectError("Jev can't be reached")

    monkeypatch.setattr(judge, "ask", ask)
    open_evaluation(client, tiny=True)
    decide_all(client, [f"{c}-E1" for c in TINY])
    client.post("/api/runs/eval-1/finish")
    found = evaluation(client)
    assert set(graded(found).values()) == {(None, None, None, None)}
    assert found["scores"]["grade"] is None


def test_the_judges_cost_is_kept_apart_from_the_claim_agents(client, monkeypatch):
    tiny_evaluation_played_out(client, monkeypatch)
    scores = evaluation(client)["scores"]
    assert scores["judge_cost"] == pytest.approx(4 * 0.0001)
    assert scores["cost_per_claim"] == pytest.approx(0.10 / 5)


def test_with_model_name_set_the_judge_isnt_called(client, monkeypatch, judge_calls):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    tiny_evaluation_played_out(client, monkeypatch)
    found = evaluation(client)
    assert judge_calls == []
    assert set(graded(found).values()) == {(None, None, None, None)}
    assert (found["scores"]["grade"], found["scores"]["judge_cost"]) == (None, 0)


def test_with_no_openrouter_key_the_evaluation_finishes_ungraded(
    client, monkeypatch, judge_calls
):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    tiny_evaluation_played_out(client, monkeypatch)
    found = evaluation(client)
    assert found["status"] == "finished"
    assert judge_calls == []
    assert set(graded(found).values()) == {(None, None, None, None)}


def test_a_running_evaluation_has_no_grades_yet(client):
    open_evaluation(client, tiny=True)
    found = evaluation(client)
    assert set(graded(found).values()) == {(None, None, None, None)}


def test_25_copies_are_graded_at_once(client, monkeypatch):
    def ask(_):
        time.sleep(2)
        return B

    monkeypatch.setattr(judge, "ask", ask)
    run = open_evaluation(client).json()
    decide_all(client, [c["claim_id"] for c in run["claims"]])
    started = time.monotonic()
    client.post("/api/runs/eval-1/finish")
    assert time.monotonic() - started < 20
    assert len(evaluation(client)["claims"]) == 25
