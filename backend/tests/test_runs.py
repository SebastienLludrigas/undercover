import pytest

from backend import runs

TODOS = [
    {"content": "Work CLM-1002", "status": "in_progress"},
    {"content": "Work CLM-1001", "status": "to_do"},
]


def open_run(client, run_id="run-1", cap=2):
    return client.post("/api/runs", json={"run_id": run_id, "cap": cap})


def start(client, claim_id, run_id="run-1"):
    body = {"thread_id": f"t-{claim_id}", "run_id": run_id}
    return client.post(f"/api/claims/{claim_id}/start", json=body)


def fail(client, claim_id, error="The model timed out"):
    return client.post(f"/api/claims/{claim_id}/failure", json={"error": error})


def remaining(client, run_id="run-1"):
    return client.get(f"/api/runs/{run_id}").json()["remaining"]


def test_no_runs_yet(client):
    response = client.get("/api/runs/latest")
    assert response.status_code == 200
    assert response.json() is None


def test_start_run(client):
    open_run(client)
    run = client.get("/api/runs/latest").json()
    assert run["run_id"] == "run-1"
    assert run["cap"] == 2
    assert run["todos"] == []
    assert run["summary"] is None
    assert run["started_at"]
    assert run["finished_at"] is None
    assert run["remaining"] == ["CLM-1001", "CLM-1002"]


def test_latest_run_is_the_last_opened_in_the_same_second(client, monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: "2026-11-08T10:00:00+00:00")
    open_run(client, "run-1")
    open_run(client, "run-2")
    assert client.get("/api/runs/latest").json()["run_id"] == "run-2"


@pytest.mark.parametrize(
    "body", [{"run_id": "run-1", "cap": 0}, {"run_id": "", "cap": 1}]
)
def test_invalid_runs(client, body):
    assert client.post("/api/runs", json=body).status_code == 422


def test_update_todos(client):
    open_run(client)
    response = client.put("/api/runs/run-1/todos", json={"todos": TODOS})
    assert response.json()["todos"] == TODOS
    assert client.get("/api/runs/run-1").json()["todos"] == TODOS


@pytest.mark.parametrize(
    "todo",
    [
        {"content": "Work CLM-1001", "status": "maybe"},
        {"content": "", "status": "done"},
    ],
)
def test_invalid_todos(client, todo):
    open_run(client)
    response = client.put("/api/runs/run-1/todos", json={"todos": [todo]})
    assert response.status_code == 422
    assert client.get("/api/runs/run-1").json()["todos"] == []


def test_finish_run(client):
    open_run(client)
    client.post("/api/runs/run-1/finish", json={"summary": "Two claims decided."})
    run = client.get("/api/runs/latest").json()
    assert run["summary"] == "Two claims decided."
    assert run["finished_at"]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/api/runs/run-9", None),
        ("put", "/api/runs/run-9/todos", {"todos": []}),
        ("post", "/api/runs/run-9/finish", {"summary": "Done."}),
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
    open_run(client)
    claim = start(client, "CLM-1001").json()
    assert claim["run_id"] == "run-1"
    assert claim["thread_id"] == "t-CLM-1001"
    assert claim["attempts"] == 0


def test_the_cap(client):
    open_run(client)
    assert start(client, "CLM-1001").status_code == 200
    assert start(client, "CLM-1002").status_code == 200
    response = start(client, "CLM-1003")
    assert response.status_code == 409
    assert response.json() == {"detail": "Run run-1 has reached its cap of 2 claims"}
    assert client.get("/api/claims/CLM-1003").json()["status"] == "waiting"
    assert remaining(client) == []


def test_another_run_has_its_own_cap(client):
    open_run(client, "run-1", cap=1)
    start(client, "CLM-1001")
    open_run(client, "run-2", cap=1)
    assert start(client, "CLM-1002", "run-2").status_code == 200


def test_remaining_lists_the_runs_own_claims_first(client):
    open_run(client, cap=3)
    start(client, "CLM-1005")
    fail(client, "CLM-1005")
    assert remaining(client) == ["CLM-1005", "CLM-1001", "CLM-1002"]


def test_a_failed_claim_goes_back_in_the_queue(client):
    open_run(client)
    start(client, "CLM-1001")
    start(client, "CLM-1002")
    claim = fail(client, "CLM-1001").json()
    assert claim["status"] == "waiting"
    assert claim["attempts"] == 1
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [(s["kind"], s["content"]) for s in steps] == [
        ("error", "The model timed out")
    ]
    assert remaining(client) == ["CLM-1001"]


def test_a_claim_that_fails_twice_is_left_for_a_handler(client):
    open_run(client)
    start(client, "CLM-1001")
    start(client, "CLM-1002")
    fail(client, "CLM-1001")
    assert start(client, "CLM-1001").status_code == 200
    claim = fail(client, "CLM-1001", "No decision").json()
    assert claim["status"] == "left_for_handler"
    assert claim["attempts"] == 2
    assert start(client, "CLM-1001").status_code == 409
    assert remaining(client) == []


def test_fail_needs_a_claim_in_progress(client):
    open_run(client)
    response = fail(client, "CLM-1001")
    assert response.status_code == 409
    assert response.json() == {"detail": "Claim CLM-1001 is waiting, not in_progress"}
    start(client, "CLM-1001")
    body = {"decision": "refer", "payout": 0, "section": "9", "reason": "Unclear."}
    client.post("/api/claims/CLM-1001/decision", json=body)
    response = fail(client, "CLM-1001")
    assert response.status_code == 409
    assert response.json() == {"detail": "Claim CLM-1001 is decided, not in_progress"}
    assert client.get("/api/claims/CLM-1001/steps").json() == []


def test_fail_an_unknown_claim(client):
    assert fail(client, "CLM-9999").status_code == 404
