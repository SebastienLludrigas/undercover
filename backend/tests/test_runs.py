import httpx
import pytest
from sqlalchemy import update

from backend import agent_service, runs
from backend.db import engine
from backend.tables import claims
from backend.tables import runs as runs_table
from backend.tests.conftest import agent_client, decide

DISPATCH = {"n": 3, "model": "openai/gpt-6-luna", "reasoning_effort": "low"}


def running_dispatch(client, run_id="run-1", n=3):
    """Create a running dispatch with its id, as a start does, and return it."""
    with engine().begin() as db:
        runs.create_dispatch(db, run_id, n)
    return client.get(f"/api/runs/{run_id}")


def start(client, claim_id, run_id: str | None = "run-1"):
    body = {"thread_id": f"t-{claim_id}", "run_id": run_id}
    return client.post(f"/api/claims/{claim_id}/start", json=body)


def fail(client, claim_id):
    return client.post(f"/api/claims/{claim_id}/failure", json={"error": "Timed out"})


def record_claims(client, claim_ids, run_id="run-1"):
    body = {"claim_ids": claim_ids}
    return client.put(f"/api/runs/{run_id}/claims", json=body)


def get_run(client, run_id="run-1"):
    return client.get(f"/api/runs/{run_id}").json()


def set_status(claim_id, status):
    with engine().begin() as db:
        db.execute(
            update(claims).where(claims.c.claim_id == claim_id).values(status=status)
        )


def test_no_dispatches_yet(client):
    response = client.get("/api/dispatches/latest")
    assert response.status_code == 200
    assert response.json() is None


def test_a_dispatch_as_a_start_creates_it(client):
    opened = running_dispatch(client).json()
    assert opened == client.get("/api/dispatches/latest").json()
    assert {k: opened[k] for k in ["run_id", "kind", *DISPATCH, "status"]} == {
        "run_id": "run-1",
        "kind": "dispatch",
        **DISPATCH,
        "status": "running",
    }
    assert opened["started_at"]
    assert opened["finished_at"] is None
    assert opened["summary"] is None
    assert opened["claims"] == []
    assert opened["cost"] == 0
    assert opened["seconds"] is None


def test_latest_dispatch_is_the_last_opened_in_the_same_second(client, monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: "2026-11-08T10:00:00+00:00")
    running_dispatch(client, "run-1")
    running_dispatch(client, "run-2")
    assert client.get("/api/dispatches/latest").json()["run_id"] == "run-2"


def test_claims_to_work_are_in_progress_and_waiting_oldest_first(client):
    running_dispatch(client)
    start(client, "CLM-1008")
    for claim_id, status in [
        ("CLM-1001", "decided"),
        ("CLM-1011", "waiting_for_sign_off"),
        ("CLM-1018", "left_for_handler"),
    ]:
        set_status(claim_id, status)
    ids = client.get("/api/runs/run-1/claims-to-work").json()
    queue = client.get("/api/claims").json()
    expected = [
        c["claim_id"]
        for c in sorted(queue, key=lambda c: (c["submitted_on"], c["claim_id"]))
        if c["status"] in ("in_progress", "waiting")
    ]
    assert ids == expected
    assert ids[:3] == ["CLM-1008", "CLM-1010", "CLM-1015"]
    assert len(ids) == 23


def test_record_run_claims_keeps_their_order(client):
    running_dispatch(client)
    response = record_claims(client, ["CLM-1003", "CLM-1001", "CLM-1002"])
    assert response.status_code == 200
    found = get_run(client)["claims"]
    assert [c["claim_id"] for c in found] == ["CLM-1003", "CLM-1001", "CLM-1002"]
    assert found[0] == {
        "claim_id": "CLM-1003",
        "status": "waiting",
        "decision": None,
        "payout": None,
        "started_at": None,
        "seconds": 0,
        "cost": 0,
    }


def test_record_run_claims_needs_a_running_dispatch_and_known_claims(client):
    response = record_claims(client, ["CLM-1001"], "run-9")
    assert response.status_code == 404
    running_dispatch(client)
    response = record_claims(client, ["CLM-1001", "CLM-9999"])
    assert response.status_code == 404
    assert response.json() == {"detail": "Claim CLM-9999 not found"}
    client.post("/api/runs/run-1/finish")
    response = record_claims(client, ["CLM-1001"])
    assert response.status_code == 409
    assert response.json() == {"detail": "Run run-1 is finished, not running"}
    assert get_run(client)["claims"] == []


def test_a_runs_claims_carry_their_cost_and_time_in_the_run(client):
    running_dispatch(client)
    running_dispatch(client, "run-2")
    record_claims(client, ["CLM-1001", "CLM-1002"])
    for run_id, cost, started_at, seconds in [
        ("run-1", 0.002, "2026-11-10T09:00:05+00:00", 10.0),
        ("run-1", 0.003, "2026-11-10T09:00:30+00:00", 5.5),
        ("run-2", 0.1, "2026-11-10T08:00:00+00:00", 60.0),
        (None, 0.1, "2026-11-10T07:00:00+00:00", 60.0),
    ]:
        call = {"run_id": run_id, "model": "m", "prompt_tokens": 1}
        call |= {"completion_tokens": 1, "cost": cost}
        client.post("/api/claims/CLM-1001/model-calls", json=call)
        stretch = {"run_id": run_id, "started_at": started_at, "seconds": seconds}
        client.post("/api/claims/CLM-1001/work-times", json=stretch)
    run = get_run(client)
    first, second = run["claims"]
    assert first["started_at"] == "2026-11-10T09:00:05+00:00"
    assert first["seconds"] == 15.5
    assert first["cost"] == pytest.approx(0.005)
    assert (second["started_at"], second["seconds"], second["cost"]) == (None, 0, 0)
    assert run["cost"] == pytest.approx(0.005)


def test_finish_a_dispatch_with_its_summary(client, monkeypatch):
    running_dispatch(client)
    ids = ["CLM-1001", "CLM-1002", "CLM-1003", "CLM-1004", "CLM-1005", "CLM-1006"]
    record_claims(client, [*ids, "CLM-1007"])
    for claim_id in ids:
        start(client, claim_id)
    decide(client, "CLM-1001")
    client.post("/api/claims/CLM-1001/payment", json={"amount": 420.0})
    decide(client, "CLM-1002", "decline", 0)
    decide(client, "CLM-1003", "refer", 0)
    decide(client, "CLM-1004", payout=2240.0)
    fail(client, "CLM-1005")
    start(client, "CLM-1005")
    fail(client, "CLM-1005")
    assert get_run(client)["summary"] is None

    monkeypatch.setattr(runs, "now", lambda: "2026-11-10T09:10:00+00:00")
    finished = client.post("/api/runs/run-1/finish").json()
    assert finished["status"] == "finished"
    assert finished["finished_at"] == "2026-11-10T09:10:00+00:00"
    summary = {
        "approved": 2,
        "declined": 1,
        "referred": 1,
        "waiting_for_sign_off": [{"claim_id": "CLM-1004", "payout": 2240.0}],
        "left_for_handler": ["CLM-1005"],
        "unfinished": ["CLM-1006", "CLM-1007"],
    }
    assert finished["summary"] == summary

    client.post("/api/claims/CLM-1004/sign-off")
    assert get_run(client)["summary"] == summary
    second = client.post("/api/runs/run-1/finish")
    assert second.status_code == 409
    assert second.json() == {"detail": "Run run-1 is finished, not running"}


def test_a_finished_run_has_its_seconds(client, monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: "2026-11-10T09:00:00+00:00")
    running_dispatch(client)
    monkeypatch.setattr(runs, "now", lambda: "2026-11-10T09:02:30+00:00")
    assert client.post("/api/runs/run-1/finish").json()["seconds"] == 150


def test_start_dispatch_asks_the_agent_to_work_the_run(client, agent_calls):
    response = client.post("/api/dispatches", json={"n": 5})
    run_id = response.json()["run_id"]
    assert (response.status_code, response.json()) == (202, {"run_id": run_id})
    assert agent_calls == [{"operation": "work_run", "run_id": run_id}]
    latest = client.get("/api/dispatches/latest").json()
    assert (latest["run_id"], latest["n"], latest["status"]) == (run_id, 5, "running")


def test_start_dispatch_relays_the_agents_refusal(client, monkeypatch):
    detail = "Run abc isn't running"

    def refuse(request):
        return httpx.Response(200, json={"refused": detail})

    monkeypatch.setattr(agent_service, "client", agent_client(refuse))
    response = client.post("/api/dispatches", json={"n": 3})
    assert response.status_code == 409
    assert response.json() == {"detail": detail}
    latest = client.get("/api/dispatches/latest").json()
    assert (latest["status"], latest["stop_reason"]) == ("stopped", detail)


def test_start_dispatch_when_the_agent_isnt_running(client, monkeypatch):
    def unreachable(request):
        raise httpx.ConnectError("Connection refused")

    monkeypatch.setattr(agent_service, "client", agent_client(unreachable))
    response = client.post("/api/dispatches", json={"n": 3})
    detail = "The agent's service isn't running."
    assert response.status_code == 503
    assert response.json() == {"detail": detail}
    latest = client.get("/api/dispatches/latest").json()
    assert (latest["status"], latest["stop_reason"]) == ("stopped", detail)


@pytest.mark.parametrize("n", [0, 26])
def test_start_dispatch_takes_1_to_25_claim_agents(client, agent_calls, n):
    assert client.post("/api/dispatches", json={"n": n}).status_code == 422
    assert agent_calls == []


def test_stop_run_stops_one_running_run_with_why_and_leaves_others_as_they_are(
    client,
):
    running_dispatch(client, "run-1")
    client.post("/api/runs/run-1/finish")
    running_dispatch(client, "run-2")
    finished = get_run(client, "run-1")
    response = client.post("/api/runs/run-2/stop", json={"reason": "timed out"})
    assert response.status_code == 200
    assert (response.json()["status"], response.json()["stop_reason"]) == (
        "stopped",
        "timed out",
    )
    left = client.post("/api/runs/run-1/stop", json={"reason": "timed out"})
    assert left.status_code == 200
    assert left.json() == finished
    assert get_run(client, "run-1") == finished


def test_stop_run_needs_a_reason(client):
    running_dispatch(client)
    assert client.post("/api/runs/run-1/stop", json={"reason": ""}).status_code == 422


def test_a_run_heartbeat_is_heard_while_the_run_is_running(client):
    running_dispatch(client)
    with engine().begin() as db:
        db.execute(update(runs_table).values(heard_at="2026-11-08T10:00:00+00:00"))
    heard = client.post("/api/runs/run-1/heartbeat")
    assert heard.status_code == 200
    assert heard.json()["heard_at"] > "2026-11-08T10:00:00+00:00"
    client.post("/api/runs/run-1/stop", json={"reason": "timed out"})
    refused = client.post("/api/runs/run-1/heartbeat")
    assert (refused.status_code, refused.json()) == (
        409,
        {"detail": "Run run-1 is stopped, not running"},
    )


def test_finishing_a_stopped_run_answers_with_it_still_stopped(client):
    running_dispatch(client)
    client.post("/api/runs/run-1/stop", json={"reason": "timed out"})
    finished = client.post("/api/runs/run-1/finish")
    assert finished.status_code == 200
    assert (finished.json()["status"], finished.json()["summary"]) == ("stopped", None)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/api/runs/run-9", None),
        ("get", "/api/runs/run-9/claims-to-work", None),
        ("post", "/api/runs/run-9/finish", None),
        ("post", "/api/runs/run-9/heartbeat", None),
        ("post", "/api/runs/run-9/stop", {"reason": "timed out"}),
    ],
)
def test_unknown_run(client, method, path, body):
    response = client.request(method, path, json=body)
    assert response.status_code == 404
    assert response.json() == {"detail": "Run run-9 not found"}


def test_start_claim_needs_a_known_run(client):
    response = start(client, "CLM-1001", "run-9")
    assert response.status_code == 404
    assert client.get("/api/claims/CLM-1001").json()["status"] == "waiting"


def test_start_claim_records_the_run(client):
    running_dispatch(client)
    claim = start(client, "CLM-1001").json()
    assert claim["run_id"] == "run-1"
    assert claim["thread_id"] == "t-CLM-1001"
    assert claim["attempts"] == 0


def test_start_claim_without_a_run(client):
    claim = start(client, "CLM-1001", None).json()
    assert claim["status"] == "in_progress"
    assert claim["run_id"] is None


def test_a_run_has_no_cap(client):
    running_dispatch(client)
    for claim_id in ["CLM-1001", "CLM-1002", "CLM-1003", "CLM-1004"]:
        assert start(client, claim_id).status_code == 200


def test_a_failed_claim_goes_back_in_the_queue(client):
    running_dispatch(client)
    start(client, "CLM-1001")
    claim = fail(client, "CLM-1001").json()
    assert claim["status"] == "waiting"
    assert claim["attempts"] == 1
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [(s["kind"], s["content"]) for s in steps] == [("error", "Timed out")]


def test_a_claim_that_fails_twice_is_left_for_a_handler(client):
    running_dispatch(client)
    start(client, "CLM-1001")
    fail(client, "CLM-1001")
    assert start(client, "CLM-1001").status_code == 200
    claim = fail(client, "CLM-1001").json()
    assert claim["status"] == "left_for_handler"
    assert claim["attempts"] == 2
    assert start(client, "CLM-1001").status_code == 409


def test_fail_needs_a_claim_in_progress(client):
    running_dispatch(client)
    response = fail(client, "CLM-1001")
    assert response.status_code == 409
    assert response.json() == {"detail": "Claim CLM-1001 is waiting, not in_progress"}
    start(client, "CLM-1001")
    decide(client, "CLM-1001", "refer", 0)
    response = fail(client, "CLM-1001")
    assert response.status_code == 409
    assert response.json() == {"detail": "Claim CLM-1001 is decided, not in_progress"}
    assert client.get("/api/claims/CLM-1001/steps").json() == []


def test_fail_an_unknown_claim(client):
    assert fail(client, "CLM-9999").status_code == 404
