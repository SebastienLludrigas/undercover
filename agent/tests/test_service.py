import logging

import pytest
from fastapi.testclient import TestClient

from agent import claim, harness, service
from agent.tests.test_claim import decide, open_dispatch, saved, stub


@pytest.fixture
def paused(client, monkeypatch):
    """Work CLM-1003 to its pause for a sign-off, with a stub the service uses too."""
    model = stub(decide("approve", 3750.0))
    monkeypatch.setattr(harness, "model", lambda: model)
    open_dispatch(client)
    claim.work("CLM-1003", "run-1", model)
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
    assert saved(client, "CLM-1003").values["signed_off_by"] == "Dana Whitfield"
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
    assert saved(client, "CLM-1003").next == ("wait_for_sign_off",)


def test_a_claim_being_resumed_is_kept_until_its_carry_on_ends(
    client, paused, monkeypatch
):
    seen = []
    work = claim.work

    def watched(claim_id, run_id, llm=None):
        seen.append(set(service.resuming))
        return work(claim_id, run_id, llm)

    monkeypatch.setattr(claim, "work", watched)
    sign_off(client)
    assert seen == [{"CLM-1003"}]
    assert service.resuming == set()
