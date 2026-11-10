import pytest
from sqlalchemy import select

from backend.db import engine
from backend.tables import model_calls, work_times

MODEL_CALL = {
    "model": "openai/gpt-6-luna",
    "prompt_tokens": 1200,
    "completion_tokens": 80,
    "cost": 0.0021,
}

WORK_TIME = {"started_at": "2026-11-10T09:00:00+00:00", "seconds": 12.5}


@pytest.fixture(autouse=True)
def run(client):
    client.post(
        "/api/runs/dispatches",
        json={"run_id": "run-1", "n": 3, "model": "m", "reasoning_effort": "low"},
    )


def rows(table):
    with engine().connect() as db:
        return [dict(row) for row in db.execute(select(table)).mappings()]


def test_record_model_call_with_a_run(client):
    body = {"run_id": "run-1", **MODEL_CALL}
    response = client.post("/api/claims/CLM-1001/model-calls", json=body)
    assert response.status_code == 200
    [found] = rows(model_calls)
    assert {k: found[k] for k in ["claim_id", *body]} == {
        "claim_id": "CLM-1001",
        **body,
    }
    assert found["created_at"]


def test_record_model_call_without_a_run(client):
    body = {"run_id": None, **MODEL_CALL}
    assert client.post("/api/claims/CLM-1001/model-calls", json=body).is_success
    assert rows(model_calls)[0]["run_id"] is None


def test_record_work_time_with_a_run(client):
    body = {"run_id": "run-1", **WORK_TIME}
    response = client.post("/api/claims/CLM-1001/work-times", json=body)
    assert response.status_code == 200
    [found] = rows(work_times)
    assert {k: found[k] for k in ["claim_id", *body]} == {
        "claim_id": "CLM-1001",
        **body,
    }


def test_record_work_time_without_a_run(client):
    body = {"run_id": None, **WORK_TIME}
    assert client.post("/api/claims/CLM-1001/work-times", json=body).is_success
    assert rows(work_times)[0]["run_id"] is None


@pytest.mark.parametrize(
    ("path", "record"), [("model-calls", MODEL_CALL), ("work-times", WORK_TIME)]
)
def test_an_unknown_claim_or_run(client, path, record):
    body = {"run_id": "run-1", **record}
    response = client.post(f"/api/claims/CLM-9999/{path}", json=body)
    assert response.status_code == 404
    assert response.json() == {"detail": "Claim CLM-9999 not found"}
    body = {"run_id": "run-9", **record}
    response = client.post(f"/api/claims/CLM-1001/{path}", json=body)
    assert response.status_code == 404
    assert response.json() == {"detail": "Run run-9 not found"}
    assert rows(model_calls) == rows(work_times) == []


@pytest.mark.parametrize(
    ("path", "record"), [("model-calls", MODEL_CALL), ("work-times", WORK_TIME)]
)
def test_run_id_is_required(client, path, record):
    response = client.post(f"/api/claims/CLM-1001/{path}", json=record)
    assert response.status_code == 422
