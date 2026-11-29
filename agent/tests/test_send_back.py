import json
import time
from datetime import UTC, datetime, timedelta
from functools import partial

import anyio
import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, ToolMessage
from sqlalchemy import update

from agent import api, claim, dispatcher, harness, heartbeat, service, tools
from agent.tests.test_claim import (
    approve,
    backend_claim,
    call,
    check_stub,
    open_dispatch,
    saved,
    stub,
)
from agent.tests.test_dispatcher import only_waiting
from agent.tests.test_pause import held, watch_payments
from backend.db import engine
from backend.tables import claims
from backend.tests.test_versions import add_version

NOTE = "The Meridian Air refund was already paid. Take it off the payout."


def send_back(client, claim_id="CLM-1010", note=NOTE):
    response = client.post(f"/api/claims/{claim_id}/send-back", json={"note": note})
    assert response.status_code == 200
    return response.json()


def resumed_with(monkeypatch, *replies):
    """Give the claim agents of the current version a stub with the replies."""
    model = stub(*replies)
    monkeypatch.setattr(harness, "model", lambda _: model)
    return model


def told(model):
    """The handler's messages the model was given at its first call."""
    return [m.text for m in model.prompts[0] if isinstance(m, HumanMessage)][1:]


def test_a_sent_back_claim_is_decided_again(client, run_id, monkeypatch):
    held(run_id)
    payments = watch_payments(monkeypatch)
    model = resumed_with(monkeypatch, *approve("CLM-1010", 900.0))
    send_back(client)
    decided = backend_claim(client, "CLM-1010")
    assert decided["status"] == "decided"
    assert decided["decision"]["payout"] == 900.0
    assert decided["decision"]["calculation"]["payout"] == 900.0
    assert payments == [900.0]
    [kept] = decided["sent_back_decisions"]
    assert (kept["payout"], kept["note"]) == (1350.0, NOTE)
    last = model.prompts[0][-1]
    assert isinstance(last, HumanMessage)
    assert last.text.startswith("Dana Whitfield, a senior claims handler, sent your")
    assert f'"{NOTE}"' in last.text
    state = saved(client, "CLM-1010")
    assert (state.interrupts, state.next) == ((), ())


def test_the_handlers_message_is_no_step_of_the_agents(client, run_id, monkeypatch):
    held(run_id)
    resumed_with(monkeypatch, *approve("CLM-1010", 900.0))
    send_back(client)
    steps = client.get("/api/claims/CLM-1010/steps").json()
    assert [s for s in steps if NOTE in s["content"]] == [
        s for s in steps if s["kind"] == "sent_back"
    ]


def test_the_note_never_reaches_the_claim_as_the_agent_reads_it(
    client, route, run_id, monkeypatch
):
    held(run_id)
    model = resumed_with(monkeypatch, call("get_claim"), *approve("CLM-1010", 900.0))
    send_back(client)
    [read] = [m for m in model.prompts[1] if isinstance(m, ToolMessage)][-1:]
    assert read.name == "get_claim"
    assert NOTE not in read.text
    assert "sent_back_decisions" not in json.loads(read.text)
    replies = saved(client, "CLM-1010").values["messages"]
    [after] = [m for m in replies if getattr(m, "name", "") == "record_decision"][-1:]
    assert NOTE not in after.text


def test_claim_as_read_leaves_out_the_decisions_sent_back():
    found = {"claim_id": "CLM-1010", "story": "S.", "sent_back_decisions": [{}]}
    assert tools.claim_as_read(found) == {"claim_id": "CLM-1010", "story": "S."}


def test_the_check_never_reads_the_note(client, run_id, unheard, monkeypatch):
    held(run_id)
    send_back(client)
    claim.work("CLM-1010", run_id, stub())
    assert backend_claim(client, "CLM-1010")["status"] == "waiting"
    checked = check_stub()
    monkeypatch.setattr(harness, "check_model", lambda: checked)
    claim.work("CLM-1010", run_id, stub(*approve("CLM-1010", 900.0)))
    [prompt] = checked.prompts
    assert all(NOTE not in m.text for m in prompt)


def test_a_sent_back_claim_has_its_full_allowance_of_model_calls(
    client, run_id, monkeypatch
):
    reading = [call("get_claim") for _ in range(26)]
    claim.work("CLM-1010", run_id, stub(*reading, *approve("CLM-1010", 1350.0)))
    assert saved(client, "CLM-1010").values["model_calls"] == 29
    more = [call("get_claim") for _ in range(27)]
    model = resumed_with(monkeypatch, *more, *approve("CLM-1010", 900.0))
    send_back(client)
    assert len(model.prompts) == 30
    assert backend_claim(client, "CLM-1010")["decision"]["payout"] == 900.0


def test_the_note_message_is_the_agents_code_not_its_instructions(
    client, run_id, monkeypatch
):
    held(run_id)
    add_version(2, instructions="Decide the claim.")
    model = resumed_with(monkeypatch, *approve("CLM-1010", 900.0))
    send_back(client)
    assert model.prompts[0][0].text == "Decide the claim."
    message = model.prompts[0][-1].text
    for words in [
        "a senior handler's review",
        "policy wording",
        "claims manual",
        "refer the claim to a handler",
    ]:
        assert words in message


def test_a_claim_can_be_sent_back_twice(client, run_id, monkeypatch):
    held(run_id)
    model = resumed_with(monkeypatch, *approve("CLM-1010", 1200.0))
    send_back(client)
    again = backend_claim(client, "CLM-1010")
    assert again["status"] == "waiting_for_sign_off"
    assert again["decision"]["payout"] == 1200.0
    assert harness.paused(again)
    model = resumed_with(monkeypatch, *approve("CLM-1010", 900.0))
    send_back(client, note="Still too high.")
    found = backend_claim(client, "CLM-1010")
    assert found["status"] == "decided"
    assert [d["note"] for d in found["sent_back_decisions"]] == [
        NOTE,
        "Still too high.",
    ]
    assert [d["payout"] for d in found["sent_back_decisions"]] == [1350.0, 1200.0]
    assert told(model)[-1].endswith(
        '"Still too high.". Your earlier decision no longer stands, and nothing '
        "has been paid on it. Treat the note as a senior handler's review of your "
        "decision: check what it asks against the policy wording and the claims "
        "manual, as you check everything else, and record a new decision. When the "
        "wording doesn't support what the note asks, refer the claim to a handler "
        "and say why."
    )


def test_a_send_back_the_agent_never_heard_is_worked_by_the_next_dispatch(
    client, run_id, unheard
):
    held(run_id)
    send_back(client)
    assert unheard[-1] == "/claims/CLM-1010/resume"
    open_dispatch(client, "run-2")
    model = stub(*approve("CLM-1010", 900.0))
    assert claim.work("CLM-1010", "run-2", model) == "CLM-1010  approve  $900.00"
    assert f'"{NOTE}"' in model.prompts[0][-1].text
    assert backend_claim(client, "CLM-1010")["run_id"] == "run-2"


def test_a_claim_stopped_before_its_pause_is_resumed_with_the_note(
    client, run_id, unheard
):
    def stopped(value):
        raise KeyboardInterrupt

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(harness, "interrupt", stopped)
        with pytest.raises(KeyboardInterrupt):
            held(run_id)
    assert saved(client, "CLM-1010").interrupts == ()
    send_back(client)
    open_dispatch(client, "run-2")
    model = stub(*approve("CLM-1010", 900.0))
    assert claim.work("CLM-1010", "run-2", model) == "CLM-1010  approve  $900.00"
    assert f'"{NOTE}"' in model.prompts[0][-1].text


def quiet_for(claim_id, minutes):
    at = datetime.now(UTC) - timedelta(minutes=minutes)
    with engine().begin() as db:
        db.execute(
            update(claims)
            .where(claims.c.claim_id == claim_id)
            .values(resume_heard_at=at.isoformat(timespec="seconds"))
        )


def test_a_dispatch_leaves_a_resumes_claim_alone_until_it_goes_quiet(
    client, run_id, unheard
):
    held(run_id)
    send_back(client)
    api.take_sent_back_claim("CLM-1010", None)
    only_waiting(["CLM-1010"])
    open_dispatch(client, "run-2")
    model = stub(*approve("CLM-1010", 900.0))
    assert dispatcher.dispatch("run-2", 3, partial(claim.work, llm=model)) == []
    quiet_for("CLM-1010", 6)
    open_dispatch(client, "run-3")
    lines = dispatcher.dispatch("run-3", 3, partial(claim.work, llm=model))
    assert lines == ["CLM-1010  approve  $900.00"]


def test_a_resume_and_a_dispatch_take_a_sent_back_claim_once(
    client, run_id, unheard, monkeypatch
):
    held(run_id)
    send_back(client)
    model = resumed_with(monkeypatch, *approve("CLM-1010", 900.0))
    tasks = BackgroundTasks()
    take = api.take_sent_back_claim

    def resume_first(claim_id, run_id):
        if run_id == "run-2":
            service.resume_claim(claim_id, tasks)
        return take(claim_id, run_id)

    monkeypatch.setattr(api, "take_sent_back_claim", resume_first)
    open_dispatch(client, "run-2")
    lost = claim.work("CLM-1010", "run-2", stub())
    assert lost == "CLM-1010  taken by a resume"
    anyio.run(tasks)
    found = backend_claim(client, "CLM-1010")
    assert (found["decision"]["payout"], found["status"]) == (900.0, "decided")
    assert len(model.prompts) == 3


def test_a_resume_is_refused_a_claim_a_dispatch_took(client, run_id, unheard):
    held(run_id)
    send_back(client)
    api.take_sent_back_claim("CLM-1010", run_id)
    response = TestClient(service.app).post("/claims/CLM-1010/resume")
    assert response.status_code == 409
    assert response.json() == {"detail": "Claim CLM-1010 is in_progress, not sent_back"}


def test_a_resume_tells_the_app_while_it_works(client, run_id, monkeypatch):
    held(run_id)
    beats = []
    monkeypatch.setattr(api, "resume_heartbeat", beats.append)
    monkeypatch.setattr(heartbeat, "INTERVAL", 0.01)

    class Slow(type(stub())):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            time.sleep(0.05)
            return super()._generate(messages, stop, run_manager, **kwargs)

    model = Slow(messages=iter(approve("CLM-1010", 900.0)))
    monkeypatch.setattr(harness, "model", lambda _: model)
    send_back(client)
    count = len(beats)
    assert count >= 3
    assert set(beats) == {"CLM-1010"}
    time.sleep(0.05)
    assert len(beats) == count
