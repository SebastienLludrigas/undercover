import json

import httpx
import pytest

from backend import agent_service
from backend.db import ROOT
from backend.tests.conftest import agent_client

EVALUATION = {"n": 5, "model": "openai/gpt-6-luna", "reasoning_effort": "low"}
TINY = ["CLM-1007", "CLM-1015", "CLM-1017", "CLM-1020", "CLM-1021"]
HELD_OUT_TINY = ["CLM-1104", "CLM-1106", "CLM-1110", "CLM-1112", "CLM-1114"]


def open_evaluation(client, run_id="eval-1", eval_set="evaluation", tiny=False):
    body = {"run_id": run_id, "eval_set": eval_set, "tiny": tiny, **EVALUATION}
    return client.post("/api/runs/evaluations", json=body)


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
    assert copied(run) == [f"{c}-E1" for c in by_age(queue)]
    assert all(c["status"] == "waiting" for c in run["claims"])


def test_a_copy_takes_the_claims_record_but_not_where_it_stands(client):
    client.post("/api/claims/CLM-1001/start", json={"thread_id": "t-1", "run_id": None})
    body = {"decision": "refer", "payout": 0, "section": "3", "reason": "R."}
    client.post("/api/claims/CLM-1001/decision", json=body)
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
            "decision",
            "payment",
        }
        assert (found["decision"], found["payment"]) == (None, None)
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
    dispatch = {"run_id": "run-1", **EVALUATION}
    client.post("/api/runs/dispatches", json=dispatch)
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
    decision = {"decision": "approve", "payout": 2000, "section": "4", "reason": "R."}
    client.post("/api/claims/CLM-1020-E1/decision", json=decision)
    held = client.get("/api/claims/CLM-1020-E1").json()
    assert held["status"] == "waiting_for_sign_off"
    response = client.post(
        "/api/claims/CLM-1020-E1/sign-off", json={"handler_id": "HND-01"}
    )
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
    body |= EVALUATION | change
    assert client.post("/api/runs/evaluations", json=body).status_code == 422


def test_start_evaluation_asks_the_agents_service(client, monkeypatch):
    seen = []

    def service(request):
        seen.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(202, json={"run_id": "eval-7"})

    monkeypatch.setattr(agent_service, "client", agent_client(service))
    body = {"n": 5, "eval_set": "held_out", "tiny": True}
    response = client.post("/api/evaluations", json=body)
    assert response.status_code == 202
    assert response.json() == {"run_id": "eval-7"}
    assert seen == [("POST", "/evaluations", body)]


@pytest.mark.parametrize("change", [{"eval_set": "other"}, {"n": 0}, {"n": 26}])
def test_start_evaluation_needs_a_known_set_and_1_to_25(client, agent_calls, change):
    body = {"n": 5, "eval_set": "evaluation", "tiny": False} | change
    assert client.post("/api/evaluations", json=body).status_code == 422
    assert agent_calls == []
