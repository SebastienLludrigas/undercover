import logging
import threading

import anyio
import httpx
import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from pydantic import Field

from agent import api, claim, harness, service
from agent.tests.test_claim import USAGE, decide, open_dispatch, saved, stub
from agent.tests.test_dispatcher import SIX, ClaimStub, only_waiting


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


@pytest.fixture(autouse=True)
def no_run_going(monkeypatch):
    """Give each test a service with no run going."""
    monkeypatch.setattr(service, "running", threading.Lock())


@pytest.fixture
def referring(client, monkeypatch):
    """Leave six claims waiting, and give the service a stub that refers each."""
    only_waiting(SIX)
    model = ClaimStub()
    monkeypatch.setattr(harness, "model", lambda: model)
    monkeypatch.delenv("MODEL_NAME", raising=False)
    return model


class HeldStub(ClaimStub):
    """A referring stub that holds every claim until `release` is set, and sets
    `entered` once a claim is inside."""

    entered: threading.Event = Field(default_factory=threading.Event)
    release: threading.Event = Field(default_factory=threading.Event)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.entered.set()
        assert self.release.wait(5)
        return super()._generate(messages, stop, run_manager, **kwargs)


def start(n=3):
    return TestClient(service.app).post("/dispatches", json={"n": n})


def latest(client):
    return client.get("/api/dispatches/latest").json()


def test_a_dispatch_starts_at_once_and_runs_in_the_background(client, referring):
    tasks = BackgroundTasks()
    answer = service.start_dispatch(service.StartDispatch(n=3), tasks)
    assert latest(client) is None
    anyio.run(tasks)
    run = api.get_run(answer["run_id"])
    assert answer == {"run_id": run["run_id"]}
    assert (run["kind"], run["n"], run["model"], run["reasoning_effort"]) == (
        "dispatch",
        3,
        "openai/gpt-6-luna",
        "low",
    )
    assert run["status"] == "finished"
    assert sorted(c["claim_id"] for c in run["claims"]) == SIX
    assert all(c["status"] == "decided" for c in run["claims"])
    assert run["cost"] == pytest.approx(6 * USAGE["cost"])
    assert run["seconds"] is not None


def test_one_dispatch_at_a_time(client, monkeypatch):
    only_waiting(SIX)
    model = HeldStub()
    monkeypatch.setattr(harness, "model", lambda: model)
    answers = []
    first = threading.Thread(target=lambda: answers.append(start()))
    first.start()
    assert model.entered.wait(5)
    second = start()
    assert second.status_code == 409
    assert second.json() == {"detail": "A dispatch or evaluation is already running"}
    model.release.set()
    first.join(5)
    assert answers[0].status_code == 202
    assert api.get_run(answers[0].json()["run_id"])["status"] == "finished"
    third = start()
    assert third.status_code == 202
    assert latest(client)["run_id"] == third.json()["run_id"]


def test_the_services_startup_stops_a_running_dispatch(client):
    open_dispatch(client, "run-1")
    api.finish_run("run-1")
    open_dispatch(client, "run-2")
    finished = api.get_run("run-1")
    with TestClient(service.app):
        pass
    assert api.get_run("run-2")["status"] == "stopped"
    assert api.get_run("run-1") == finished


def test_a_dispatch_whose_dispatcher_fails_is_stopped(
    client, referring, monkeypatch, caplog
):
    def unreachable(run_id):
        raise httpx.ConnectError("Connection refused")

    listed = api.list_claims_to_work
    monkeypatch.setattr(api, "list_claims_to_work", unreachable)
    response = start()
    assert response.status_code == 202
    assert api.get_run(response.json()["run_id"])["status"] == "stopped"
    assert "Connection refused" in caplog.text
    monkeypatch.setattr(api, "list_claims_to_work", listed)
    assert start().status_code == 202
    assert latest(client)["status"] == "finished"


@pytest.mark.parametrize("n", [0, 26])
def test_a_dispatch_takes_1_to_25_claim_agents(client, n):
    assert start(n).status_code == 422
    assert latest(client) is None


def test_the_backends_client_retries_a_refused_connection():
    with api.client() as http:
        transport = http._transport
        assert isinstance(transport, httpx.HTTPTransport)
        assert transport._pool._retries == 5
