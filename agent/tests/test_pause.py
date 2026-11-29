import anyio
import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient

from agent import api, claim, harness, service
from agent.__main__ import main as cli
from agent.tests.test_claim import (
    approve,
    backend_claim,
    decide,
    open_dispatch,
    records,
    saved,
    stub,
)
from agent.tests.test_memory import steps
from agent.tests.test_service import ApprovingStub
from backend import agent_service
from backend.tables import model_calls, work_times
from backend.tests.conftest import agent_client


@pytest.fixture(autouse=True)
def no_run_going(monkeypatch):
    """Give each test a service with no run going."""
    monkeypatch.setattr(service, "running", service.OneRun())


@pytest.fixture
def run_id(client):
    open_dispatch(client)
    return "run-1"


@pytest.fixture
def unheard(monkeypatch):
    """Keep the backend's calls to the agent's service from reaching it, so a
    sign-off leaves the claim paused. Returns the calls."""
    calls = []

    def record(request):
        calls.append(request.url.path)
        return httpx.Response(202)

    monkeypatch.setattr(agent_service, "client", agent_client(record))
    return calls


@pytest.fixture
def current_model(monkeypatch):
    """Give the claim agents of the current version a stub that never decides."""
    model = stub()
    monkeypatch.setattr(harness, "model", lambda _: model)
    return model


def held(run_id, claim_id="CLM-1010", payout=1350.0):
    """Work a claim to an approval over the limit, and return its line."""
    return claim.work(claim_id, run_id, stub(*approve(claim_id, payout)))


def watch_payments(monkeypatch):
    pay_claim, amounts = api.pay_claim, []

    def paying(claim_id, amount):
        amounts.append(amount)
        return pay_claim(claim_id, amount)

    monkeypatch.setattr(api, "pay_claim", paying)
    return amounts


def test_an_approval_over_the_limit_pauses_with_its_place_saved(client, run_id):
    assert held(run_id) == "CLM-1010  approve  $1,350.00  waiting for sign-off"
    found = backend_claim(client, "CLM-1010")
    assert found["status"] == "waiting_for_sign_off"
    [waiting] = saved(client, "CLM-1010").interrupts
    assert waiting.value == {"claim_id": "CLM-1010", "payout": 1350.0}
    harness.claim_graph.cache_clear()
    assert saved(client, "CLM-1010").interrupts == (waiting,)
    assert harness.paused(found)


def test_a_claim_worked_on_the_command_line_pauses_like_a_dispatchs(
    client, monkeypatch, capsys
):
    replies = approve("CLM-1010", 1350.0)
    monkeypatch.setattr(harness, "model", lambda _: stub(*replies))
    cli(["CLM-1010"])
    out = capsys.readouterr().out
    assert out == "CLM-1010  approve  $1,350.00  waiting for sign-off\n"
    assert harness.paused(backend_claim(client, "CLM-1010"))


def test_a_claim_that_never_paused_isnt_paused(client, run_id):
    assert not harness.paused(backend_claim(client, "CLM-1001"))
    claim.work("CLM-1001", run_id, stub(decide("decline", 0)))
    assert not harness.paused(backend_claim(client, "CLM-1001"))


def test_a_resume_after_a_sign_off_ends_the_work(
    client, run_id, current_model, monkeypatch
):
    held(run_id)
    payments = watch_payments(monkeypatch)
    signed_off = client.post("/api/claims/CLM-1010/sign-off").json()
    assert signed_off["payment"]["signed_off_by"] == "Dana Whitfield"
    state = saved(client, "CLM-1010")
    assert (state.interrupts, state.next) == ((), ())
    assert state.values["status"] == "decided"
    assert payments == []
    assert current_model.prompts == []
    assert steps(client, "CLM-1010", "memory_save") == []
    assert backend_claim(client, "CLM-1010")["payment"] == signed_off["payment"]


def test_a_resume_after_a_sign_off_saves_the_claim_to_memory(
    client, run_id, current_model, memory
):
    held(run_id)
    assert memory.events == []
    client.post("/api/claims/CLM-1010/sign-off")
    assert [session for _, session, _ in memory.events] == ["CLM-1010"] * 2
    [kept] = steps(client, "CLM-1010", "memory_save")
    assert kept["decision"]["payout"] == 1350.0
    assert not saved(client, "CLM-1010").interrupts


def test_memory_saves_an_approval_after_its_payment(
    client, run_id, memory, monkeypatch
):
    order = []
    pay_claim, put_event = api.pay_claim, memory.put_event

    def paying(claim_id, amount):
        order.append("paid")
        return pay_claim(claim_id, amount)

    def saving(op):
        order.append("saved")
        return put_event(op)

    monkeypatch.setattr(api, "pay_claim", paying)
    monkeypatch.setattr(memory, "put_event", saving)
    claim.work("CLM-1001", run_id, stub(*approve("CLM-1001", 420.0)))
    assert order == ["paid", "saved", "saved"]


def test_memory_saves_a_decline_after_its_decision(client, run_id, memory):
    assert claim.work("CLM-1001", run_id, stub(decide("decline", 0))) == (
        "CLM-1001  decline  $0.00"
    )
    assert len(memory.events) == 2
    kinds = [s["kind"] for s in client.get("/api/claims/CLM-1001/steps").json()]
    assert kinds[-1] == "memory_save"


def test_resume_claim_answers_at_once_and_works_in_no_run(
    client, run_id, current_model, unheard
):
    held(run_id)
    client.post("/api/claims/CLM-1010/sign-off")
    assert unheard == ["/claims/CLM-1010/resume"]
    tasks = BackgroundTasks()
    service.resume_claim("CLM-1010", tasks)
    assert saved(client, "CLM-1010").interrupts
    anyio.run(tasks)
    assert saved(client, "CLM-1010").interrupts == ()
    assert [s["run_id"] for s in records(work_times, "CLM-1010")] == [run_id, None]
    assert {c["run_id"] for c in records(model_calls, "CLM-1010")} == {run_id}


def resume(claim_id):
    return TestClient(service.app).post(f"/claims/{claim_id}/resume")


def refused(claim_id):
    response = resume(claim_id)
    assert response.status_code == 409
    return response.json()["detail"]


def test_resume_claim_refuses_a_claim_that_isnt_paused(client, run_id):
    assert refused("CLM-1001") == "Claim CLM-1001 isn't paused"
    claim.work("CLM-1001", run_id, stub(decide("decline", 0)))
    assert refused("CLM-1001") == "Claim CLM-1001 isn't paused"


def test_resume_claim_refuses_a_paused_claim_with_no_answer(client, run_id):
    held(run_id)
    assert refused("CLM-1010") == "Claim CLM-1010 is waiting for sign-off"
    assert saved(client, "CLM-1010").interrupts


def test_resume_claim_refuses_an_evaluations_copy(client, monkeypatch):
    model = ApprovingStub(approve={"CLM-1021-E1": 2000.0})
    monkeypatch.setattr(harness, "model", lambda _: model)
    body = {"n": 1, "eval_set": "evaluation", "tiny": True}
    TestClient(service.app).post("/evaluations", json=body)
    found = backend_claim(client, "CLM-1021-E1")
    assert found["status"] == "waiting_for_sign_off"
    state = saved(client, "CLM-1021-E1")
    assert (state.interrupts, state.next) == ((), ())
    assert refused("CLM-1021-E1") == "Claim CLM-1021-E1 isn't paused"


def test_resume_claim_refuses_a_claim_stopped_before_its_pause(
    client, run_id, unheard, monkeypatch
):
    def stopped(value):
        raise KeyboardInterrupt

    monkeypatch.setattr(harness, "interrupt", stopped)
    with pytest.raises(KeyboardInterrupt):
        held(run_id)
    state = saved(client, "CLM-1010")
    assert (state.next, state.interrupts) == (("wait_for_sign_off",), ())
    client.post("/api/claims/CLM-1010/sign-off")
    assert refused("CLM-1010") == "Claim CLM-1010 isn't paused"


def test_resume_claim_passes_on_an_unknown_claim(client):
    response = resume("CLM-9999")
    assert response.status_code == 404


def test_resume_claim_runs_while_a_dispatch_holds_the_lock(
    client, run_id, current_model, unheard
):
    held(run_id)
    client.post("/api/claims/CLM-1010/sign-off")
    service.running.take("A dispatch")
    with pytest.raises(HTTPException):
        service.running.take("A dispatch")
    assert resume("CLM-1010").status_code == 202
    assert saved(client, "CLM-1010").interrupts == ()
