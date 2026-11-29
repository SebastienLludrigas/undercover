import threading
import time

import pytest

from agent import api, claim, harness
from agent.__main__ import main as cli
from agent.tests.conftest import ACCEPTED, invoke, settle
from agent.tests.test_claim import (
    approve,
    backend_claim,
    decide,
    records,
    saved,
    stub,
)
from agent.tests.test_dispatcher import only_waiting
from agent.tests.test_entrypoint import ApprovingStub, HeldStub
from agent.tests.test_memory import steps
from backend.tables import model_calls, work_times
from backend.tests.test_runs import running_dispatch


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
    client, run_id, current_model, unheard, monkeypatch
):
    held(run_id)
    client.post("/api/claims/CLM-1010/sign-off")
    assert unheard == [resume_payload("CLM-1010")]
    release, resume_claim = threading.Event(), claim.resume
    monkeypatch.setattr(claim, "resume", lambda c: release.wait(5) and resume_claim(c))
    assert invoke(resume_payload("CLM-1010")).json() == ACCEPTED
    assert saved(client, "CLM-1010").interrupts
    release.set()
    settle()
    assert saved(client, "CLM-1010").interrupts == ()
    assert [s["run_id"] for s in records(work_times, "CLM-1010")] == [run_id, None]
    assert {c["run_id"] for c in records(model_calls, "CLM-1010")} == {run_id}


def resume_payload(claim_id):
    return {"operation": "resume_claim", "claim_id": claim_id}


def refused(claim_id):
    return invoke(resume_payload(claim_id)).json()["refused"]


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
    assert client.post("/api/evaluations", json=body).status_code == 202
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
    assert refused("CLM-9999") == "Claim CLM-9999 not found"


def test_a_resume_runs_beside_a_dispatch(client, run_id, unheard, monkeypatch):
    only_waiting(["CLM-1001", "CLM-1010"])
    held(run_id)
    running_dispatch(client, "run-2", 1)
    model = HeldStub()
    monkeypatch.setattr(harness, "model", lambda _: model)
    assert invoke({"operation": "work_run", "run_id": "run-2"}).json() == ACCEPTED
    assert model.entered.wait(5)
    client.post("/api/claims/CLM-1010/sign-off")
    assert invoke(resume_payload("CLM-1010")).json() == ACCEPTED
    deadline = time.monotonic() + 10
    while saved(client, "CLM-1010").interrupts and time.monotonic() < deadline:
        time.sleep(0.01)
    assert saved(client, "CLM-1010").interrupts == ()
    assert api.get_run("run-2")["status"] == "running"
    model.release.set()
    settle()
