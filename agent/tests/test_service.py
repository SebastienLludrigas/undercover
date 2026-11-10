import logging
import time

import pytest
from fastapi.testclient import TestClient

from agent import claim, harness, service
from agent.tests.test_claim import decide, records, stub, thread
from backend.tables import work_times


@pytest.fixture
def paused(client, monkeypatch):
    """Work CLM-1003 to its pause for a sign-off, with a stub the service uses too."""
    model = stub(decide("approve", 3750.0))
    monkeypatch.setattr(harness, "model", lambda: model)
    client.post("/api/runs", json={"run_id": "run-1", "cap": 1})
    claim.work_claim("CLM-1003", "run-1", model)
    return model


def sign_off(client):
    response = client.post(
        "/api/claims/CLM-1003/sign-off", json={"handler_id": "HND-01"}
    )
    assert response.status_code == 200
    return response.json()


def test_a_sign_off_carries_the_claim_on(client, paused, recorder, caplog):
    before = client.get("/api/claims/CLM-1003").json()
    calls = len(paused.prompts)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        signed_off = sign_off(client)
    found = client.get("/api/claims/CLM-1003").json()
    assert found["status"] == "decided"
    assert found["payment"] == {
        "amount": 3750.0,
        "paid_at": found["payment"]["paid_at"],
        "signed_off_by": "Dana Whitfield",
        "signed_off_at": signed_off["decision"]["signed_off_at"],
    }
    assert found["thread_id"] == before["thread_id"]
    assert found["attempts"] == 0
    assert len(paused.prompts) == calls
    assert "CLM-1003  approve  $3,750.00" in caplog.messages
    state = harness.claim_graph().get_state(thread(client, "CLM-1003"))
    assert state.values["signed_off_by"] == "Dana Whitfield"
    assert recorder.roots == [f"CLM-1003-{before['thread_id']}"]


def test_a_second_resume_is_refused(client, paused):
    sign_off(client)
    payment = client.get("/api/claims/CLM-1003").json()["payment"]
    response = TestClient(service.app).post("/claims/CLM-1003/resume")
    assert response.status_code == 409
    assert response.json() == {"detail": "Claim CLM-1003 is decided, not in_progress"}
    assert client.get("/api/claims/CLM-1003").json()["payment"] == payment


def test_a_claim_waiting_for_sign_off_is_not_resumed(client, paused):
    before = client.get("/api/claims/CLM-1003").json()
    response = TestClient(service.app).post("/claims/CLM-1003/resume")
    assert response.status_code == 409
    assert client.get("/api/claims/CLM-1003").json() == before
    state = harness.claim_graph().get_state(thread(client, "CLM-1003"))
    assert state.next == ("wait_for_sign_off",)


def test_the_wait_for_a_sign_off_is_not_work_time(client, paused):
    [paused_stretch] = records(work_times, "CLM-1003")
    assert paused_stretch["run_id"] == "run-1"
    time.sleep(1)
    sign_off(client)
    stretches = records(work_times, "CLM-1003")
    assert [s["run_id"] for s in stretches] == ["run-1", None]
    assert sum(s["seconds"] for s in stretches) < 1
