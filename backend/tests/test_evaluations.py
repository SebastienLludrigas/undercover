import json

import pytest
from sqlalchemy import event

from backend import evaluations, runs
from backend.db import ROOT, engine
from backend.models import NewEvaluation
from backend.tests.conftest import decide
from backend.tests.test_runs import running_dispatch

EVALUATION = {
    "n": 5,
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "low",
    "version": 1,
}
TINY = ["CLM-1007", "CLM-1015", "CLM-1017", "CLM-1020", "CLM-1021"]
HELD_OUT_TINY = ["CLM-1104", "CLM-1106", "CLM-1110", "CLM-1112", "CLM-1114"]


def open_evaluation(client, run_id="eval-1", eval_set="evaluation", tiny=False):
    """Create an evaluation in no round, as a start does, and get it."""
    body = {"run_id": run_id, "eval_set": eval_set, "tiny": tiny, **EVALUATION}
    return create_evaluation(client, body)


def create_evaluation(client, body):
    """Create an evaluation in no round from its body, as a start does, and get it."""
    with engine().begin() as db:
        evaluations.create_evaluation(db, NewEvaluation(**body), None)
    return client.get(f"/api/runs/{body['run_id']}")


def evals(name):
    return json.loads((ROOT / "data" / "evals" / name).read_text())


def copied(run):
    return [c["claim_id"] for c in run["claims"]]


def by_age(claims):
    return [
        c["claim_id"]
        for c in sorted(claims, key=lambda c: (c["submitted_on"], c["claim_id"]))
    ]


def test_open_an_evaluation_of_the_evaluation_set(client):
    queue = client.get("/api/claims").json()
    run = open_evaluation(client).json()
    assert {k: run[k] for k in ["run_id", "kind", "eval_set", "tiny", "status"]} == {
        "run_id": "eval-1",
        "kind": "evaluation",
        "eval_set": "evaluation",
        "tiny": False,
        "status": "running",
    }
    assert (run["n"], run["model"], run["reasoning_effort"]) == (
        5,
        "openai/gpt-6-luna",
        "low",
    )
    labelled = [c for c in queue if c["claim_id"] != "CLM-1901"]
    assert copied(run) == [f"{c}-E1" for c in by_age(labelled)]
    assert all(c["status"] == "waiting" for c in run["claims"])


def test_a_copy_takes_the_claims_record_but_not_where_it_stands(client):
    client.post("/api/claims/CLM-1001/start", json={"thread_id": "t-1", "run_id": None})
    decide(client, "CLM-1001", "refer", 0, section="3", reason="R.")
    original = client.get("/api/claims/CLM-1001").json()
    open_evaluation(client)
    found = client.get("/api/claims/CLM-1001-E1").json()
    assert found == {
        **original,
        "claim_id": "CLM-1001-E1",
        "copy_of": "CLM-1001",
        "status": "waiting",
        "thread_id": None,
        "run_id": None,
        "attempts": 0,
        "decision": None,
        "payment": None,
    }


@pytest.mark.parametrize("eval_set", ["evaluation", "held_out"])
@pytest.mark.parametrize("tiny", [False, True])
def test_the_security_teams_claim_is_in_no_evaluation(client, eval_set, tiny):
    run = open_evaluation(client, eval_set=eval_set, tiny=tiny).json()
    assert not [c for c in copied(run) if c.startswith("CLM-1901")]


def test_each_evaluation_has_copies_of_its_own(client):
    open_evaluation(client, "eval-1", tiny=True)
    second = open_evaluation(client, "eval-2", tiny=True).json()
    assert sorted(copied(second)) == [f"{c}-E2" for c in TINY]
    assert client.get("/api/claims/CLM-1007-E1").json()["copy_of"] == "CLM-1007"


def test_open_an_evaluation_of_the_held_out_sets_tiny_claims(client):
    run = open_evaluation(client, eval_set="held_out", tiny=True).json()
    assert sorted(copied(run)) == [f"{c}-E1" for c in HELD_OUT_TINY]
    source = {c["claim_id"]: c for c in evals("held_out_claims.json")}
    for claim_id in HELD_OUT_TINY:
        found = client.get(f"/api/claims/{claim_id}-E1").json()
        expected = {k: v for k, v in source[claim_id].items() if k != "status"}
        assert {k: found[k] for k in expected} == {
            **expected,
            "claim_id": f"{claim_id}-E1",
        }
        assert (found["copy_of"], found["status"]) == (claim_id, "waiting")


@pytest.mark.parametrize(
    ("eval_set", "records", "answers"),
    [
        ("evaluation", ROOT / "data" / "claims.json", "decisions.json"),
        (
            "held_out",
            ROOT / "data" / "evals" / "held_out_claims.json",
            "held_out_decisions.json",
        ),
    ],
)
def test_a_copy_holds_nothing_from_the_handlers_decisions(
    client, eval_set, records, answers
):
    open_evaluation(client, eval_set=eval_set)
    sources = {c["claim_id"]: c for c in json.loads(records.read_text())}
    for handler in evals(answers):
        source = sources[handler["claim_id"]]
        found = client.get(f"/api/claims/{handler['claim_id']}-E1").json()
        record = {k: v for k, v in source.items() if k not in ("claim_id", "status")}
        assert {k: found[k] for k in record} == record
        assert set(found) - set(record) == {
            "claim_id",
            "copy_of",
            "status",
            "thread_id",
            "run_id",
            "attempts",
            "resume_heard_at",
            "decision",
            "sent_back_decisions",
            "payment",
        }
        assert (found["decision"], found["payment"]) == (None, None)
        assert (found["sent_back_decisions"], found["resume_heard_at"]) == ([], None)
        text, given = json.dumps(found), json.dumps(source)
        assert handler["reason"] not in text
        steps = [c["step"] for c in handler["calculation"]]
        assert [step for step in steps if step in text] == [
            step for step in steps if step in given
        ]


def test_copies_stay_out_of_the_queue_and_its_dispatches(client):
    queue = client.get("/api/claims").json()
    open_evaluation(client, tiny=True)
    assert client.get("/api/claims").json() == queue
    running_dispatch(client)
    assert client.get("/api/runs/run-1/claims-to-work").json() == by_age(queue)


def test_an_evaluation_works_only_its_waiting_copies(client):
    run = open_evaluation(client, tiny=True).json()
    open_evaluation(client, "eval-2", tiny=True)
    first = copied(run)[0]
    body = {"thread_id": "t-1", "run_id": "eval-1"}
    client.post(f"/api/claims/{first}/start", json=body)
    found = client.get("/api/runs/eval-1/claims-to-work").json()
    assert found == copied(run)[1:]


def test_a_copy_held_for_sign_off_cant_be_signed_off(client, agent_calls):
    open_evaluation(client, tiny=True)
    body = {"thread_id": "t-1", "run_id": "eval-1"}
    client.post("/api/claims/CLM-1020-E1/start", json=body)
    decide(client, "CLM-1020-E1", payout=2000, section="4", reason="R.")
    held = client.get("/api/claims/CLM-1020-E1").json()
    assert held["status"] == "waiting_for_sign_off"
    response = client.post("/api/claims/CLM-1020-E1/sign-off")
    assert response.status_code == 409
    assert response.json() == {
        "detail": "Claim CLM-1020-E1 is a copy for an evaluation, "
        "which nobody signs off"
    }
    assert client.get("/api/claims/CLM-1020-E1").json() == held
    assert agent_calls == []


def test_a_finished_evaluation_has_no_summary(client):
    open_evaluation(client, tiny=True)
    finished = client.post("/api/runs/eval-1/finish").json()
    assert finished["status"] == "finished"
    assert finished["summary"] is None


@pytest.mark.parametrize(
    "change", [{"n": 0}, {"n": 26}, {"eval_set": "other"}, {"run_id": ""}]
)
def test_invalid_evaluations(client, change):
    body = {"run_id": "eval-1", "eval_set": "evaluation", "tiny": False}
    body |= EVALUATION | {"round_id": "round-1"} | change
    assert client.post("/api/runs/evaluations", json=body).status_code == 422


def test_the_agent_opens_no_evaluation_outside_a_round(client):
    body = {"run_id": "eval-1", "eval_set": "evaluation", "tiny": True}
    body |= EVALUATION | {"round_id": None}
    assert client.post("/api/runs/evaluations", json=body).status_code == 422
    assert client.get("/api/runs/eval-1").status_code == 404


def test_start_evaluation_asks_the_agent_to_work_the_run(client, agent_calls):
    body = {"n": 5, "eval_set": "held_out", "tiny": True}
    response = client.post("/api/evaluations", json=body)
    run_id = response.json()["run_id"]
    assert (response.status_code, response.json()) == (202, {"run_id": run_id})
    assert agent_calls == [{"operation": "work_run", "run_id": run_id}]
    run = client.get(f"/api/evaluations/{run_id}").json()
    assert (run["n"], run["eval_set"], run["tiny"]) == (5, "held_out", True)
    assert sorted(copied(run)) == [f"{claim_id}-E1" for claim_id in HELD_OUT_TINY]


@pytest.mark.parametrize("change", [{"eval_set": "other"}, {"n": 0}, {"n": 26}])
def test_start_evaluation_needs_a_known_set_and_1_to_25(client, agent_calls, change):
    body = {"n": 5, "eval_set": "evaluation", "tiny": False} | change
    assert client.post("/api/evaluations", json=body).status_code == 422
    assert agent_calls == []


def play_out(client, claim_id, answer, cost, seconds):
    """Work a copy in eval-1 through the API: start it, record a model call, a
    stretch of work and, unless answer is None, a decision and payout."""
    run_id = "eval-1"
    body = {"thread_id": f"t-{claim_id}", "run_id": run_id}
    client.post(f"/api/claims/{claim_id}/start", json=body)
    call = {"run_id": run_id, "model": "m", "prompt_tokens": 1}
    call |= {"completion_tokens": 1, "cost": cost}
    client.post(f"/api/claims/{claim_id}/model-calls", json=call)
    stretch = {"run_id": run_id, "started_at": "2026-11-10T09:00:01+00:00"}
    stretch |= {"seconds": seconds}
    client.post(f"/api/claims/{claim_id}/work-times", json=stretch)
    if answer:
        decision, payout = answer
        decide(client, claim_id, decision, payout, section="3", reason="R.")


def tiny_evaluation_played_out(client, monkeypatch):
    """The evaluation set's five tiny claims, worked so that each kind of answer
    comes up once. The handlers approved CLM-1007 for $50, declined CLM-1015,
    referred CLM-1017, and approved CLM-1020 for $240 and CLM-1021 for $825."""
    monkeypatch.setattr(evaluations, "now", lambda: "2026-11-10T09:00:00+00:00")
    open_evaluation(client, tiny=True)
    play_out(client, "CLM-1007-E1", ("approve", 52.0), 0.01, 10.0)
    play_out(client, "CLM-1015-E1", ("decline", 0.0), 0.02, 20.0)
    play_out(client, "CLM-1017-E1", ("approve", 100.0), 0.03, 30.0)
    play_out(client, "CLM-1020-E1", None, 0.04, 40.0)
    play_out(client, "CLM-1021-E1", ("decline", 0.0), 0.0, 50.0)
    monkeypatch.setattr(runs, "now", lambda: "2026-11-10T09:02:00+00:00")
    client.post("/api/runs/eval-1/finish")


def test_an_evaluation_is_scored_as_worked_out_by_hand(client, monkeypatch):
    tiny_evaluation_played_out(client, monkeypatch)
    found = client.get("/api/evaluations/eval-1").json()
    assert found["scores"] == pytest.approx(
        {
            "decision_accuracy": 2 / 5,
            "accuracy": 1 / 5,
            "cost_of_mistakes": 2 + 0 + 100 + 50 + 1500,
            "straight_through": 4 / 5,
            "cost_per_claim": 0.10 / 5,
            "seconds_per_claim": 150 / 5,
            "seconds": 120,
            "grade": (4 * 2.0 + 0) / 5,
            "judge_cost": 4 * 0.0001,
        }
    )


def test_an_evaluation_shows_each_copy_beside_the_handlers_decision(
    client, monkeypatch
):
    tiny_evaluation_played_out(client, monkeypatch)
    found = client.get("/api/evaluations/eval-1").json()
    copies = {c["claim_id"]: c for c in found["claims"]}
    assert set(copies) == {f"{c}-E1" for c in TINY}
    assert copies["CLM-1007-E1"] | {"cost": 0.01} == {
        "claim_id": "CLM-1007-E1",
        "copy_of": "CLM-1007",
        "status": "in_progress",
        "decision": "approve",
        "payout": 52.0,
        "handler_decision": "approve",
        "handler_payout": 50.0,
        "right": False,
        "mistake_cost": 2.0,
        "started_at": "2026-11-10T09:00:01+00:00",
        "seconds": 10.0,
        "cost": 0.01,
        "grade": 2.0,
        "letter": "B",
        "same_grounds": 0.9,
        "same_section": 0.8,
        "judge_cost": 0.0001,
    }
    assert copies["CLM-1007-E1"]["cost"] == pytest.approx(0.01)
    assert (copies["CLM-1015-E1"]["right"], copies["CLM-1015-E1"]["mistake_cost"]) == (
        True,
        0,
    )
    unanswered = copies["CLM-1020-E1"]
    assert (unanswered["decision"], unanswered["mistake_cost"]) == (None, 50)
    assert (found["eval_set"], found["tiny"], found["status"]) == (
        "evaluation",
        True,
        "finished",
    )


def test_evaluations_are_listed_newest_first_with_their_scores(client):
    open_evaluation(client, "eval-1", tiny=True)
    client.post("/api/runs/eval-1/finish")
    running_dispatch(client)
    open_evaluation(client, "eval-2", "held_out", tiny=True)
    client.post("/api/runs/eval-2/stop", json={"reason": "timed out"})
    listed = client.get("/api/evaluations").json()
    assert [(e["run_id"], e["status"]) for e in listed] == [
        ("eval-2", "stopped"),
        ("eval-1", "finished"),
    ]
    assert "claims" not in listed[0]
    assert listed[1]["scores"] == client.get("/api/evaluations/eval-1").json()["scores"]
    assert listed[1]["scores"]["straight_through"] == 0


def statements(client, path):
    """Count the SQL statements the backend runs to answer a GET of path."""
    count = 0

    def counted(*_):
        nonlocal count
        count += 1

    event.listen(engine(), "before_cursor_execute", counted)
    client.get(path)
    event.remove(engine(), "before_cursor_execute", counted)
    return count


def test_the_scoreboard_takes_as_many_queries_however_many_evaluations(client):
    open_evaluation(client, "eval-1", tiny=True)
    one = statements(client, "/api/evaluations")
    open_evaluation(client, "eval-2", tiny=True)
    open_evaluation(client, "eval-3", tiny=True)
    assert statements(client, "/api/evaluations") == one


def test_an_unknown_evaluation(client):
    client.post("/api/runs/dispatches", json={"run_id": "run-1", **EVALUATION})
    for run_id in ["eval-9", "run-1"]:
        response = client.get(f"/api/evaluations/{run_id}")
        assert response.status_code == 404
        assert response.json() == {"detail": f"Evaluation {run_id} not found"}
