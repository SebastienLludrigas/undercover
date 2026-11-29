import json
import logging
import threading
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from backend import agent_service
from backend.claims import find_claim
from backend.db import engine
from backend.main import app
from backend.tables import claims, payments, payout_calculations
from backend.tests.conftest import (
    AGENT,
    DANA,
    MAKER,
    PRIYA,
    agent_client,
    decide,
    signed_in_as,
)
from backend.tests.test_evaluations import open_evaluation
from backend.tests.test_workflow import (  # noqa: F401
    SIGN_OFF_MESSAGE,
    held,
    pay,
    run,
    sign_off,
)

RESUME = {"operation": "resume_claim", "claim_id": "CLM-1010"}


def test_a_sign_off_pays_the_held_payout(client, agent_calls):
    held(client)
    claim = sign_off(client, "CLM-1010").json()
    assert claim["status"] == "decided"
    decision = claim["decision"]
    assert decision["signed_off_by"] == "Dana Whitfield"
    assert decision["signed_off_at"]
    assert decision["calculation"]["payout"] == 1350.0
    assert (decision["decided_by"], decision["manual_version"]) == (MAKER, "2026.2")
    assert claim["payment"] == {
        "amount": 1350.0,
        "paid_at": claim["payment"]["paid_at"],
        "signed_off_by": "Dana Whitfield",
        "signed_off_at": decision["signed_off_at"],
    }
    assert agent_calls == [RESUME]


def test_a_sign_off_asks_the_agent_once_it_is_paid(client, monkeypatch):
    heard = []

    def read_when_called(request):
        with engine().connect() as db:
            body = json.loads(request.content)
            heard.append((request.url.path, body, find_claim(db, "CLM-1010")))
        return httpx.Response(200, json={"accepted": True})

    monkeypatch.setattr(agent_service, "client", agent_client(read_when_called))
    held(client)
    sign_off(client, "CLM-1010")
    [(path, body, found)] = heard
    assert (path, body) == ("/invocations", RESUME)
    assert found["status"] == "decided"
    assert found["payment"]["amount"] == 1350.0


def unreachable(request):
    raise httpx.ConnectError("Connection refused")


def refusing(request):
    return httpx.Response(200, json={"refused": "Claim CLM-1010 isn't paused"})


def failing(request):
    return httpx.Response(500, json={"error": "Internal Server Error"})


def slow(request):
    raise httpx.ReadTimeout("timed out")


@pytest.mark.parametrize("answer", [unreachable, refusing, failing, slow])
def test_a_sign_off_stands_whatever_happens_to_its_call(
    client, monkeypatch, caplog, answer
):
    monkeypatch.setattr(agent_service, "client", agent_client(answer))
    held(client)
    with caplog.at_level(logging.WARNING):
        response = sign_off(client, "CLM-1010")
    assert response.status_code == 200
    assert response.json()["payment"]["amount"] == 1350.0
    assert "CLM-1010" in caplog.text


def test_two_sign_offs_at_once_pay_once(client):
    held(client)
    together = threading.Barrier(2)
    answers = []

    def sign():
        handler = TestClient(app, headers=signed_in_as(DANA) | AGENT)
        together.wait()
        answers.append(sign_off(handler, "CLM-1010").status_code)

    threads = [threading.Thread(target=sign) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(answers) == [200, 409]
    with engine().connect() as db:
        count = select(func.count()).where(payments.c.claim_id == "CLM-1010")
        assert db.scalar(count) == 1


def test_a_signed_off_claim_is_paid_once(client):
    held(client)
    claim = sign_off(client, "CLM-1010").json()
    paid = pay(client, "CLM-1010", 1350.0)
    assert paid.status_code == 403
    assert paid.json() == {"detail": SIGN_OFF_MESSAGE}
    assert sign_off(client, "CLM-1010").status_code == 409
    assert client.get("/api/claims/CLM-1010").json() == claim


def test_sign_off_needs_a_held_claim(client, agent_calls):
    response = sign_off(client, "CLM-1001")
    assert response.status_code == 409
    assert agent_calls == []


def test_sign_off_needs_a_handler_who_can_approve(client):
    held(client)
    response = sign_off(client, "CLM-1010", signed_in_as(PRIYA))
    assert response.status_code == 403
    assert response.json() == {
        "detail": "Priya Raman can't sign off payouts over the limit"
    }


NOTE = "The Meridian Air refund of $350 was already paid. Look at the payout again."


def send_back(client, claim_id, note=NOTE, headers=None):
    return client.post(
        f"/api/claims/{claim_id}/send-back", json={"note": note}, headers=headers
    )


def take(client, claim_id, run_id=None, headers=None):
    return client.post(
        f"/api/claims/{claim_id}/take", json={"run_id": run_id}, headers=headers
    )


def calculations(claim_id):
    with engine().connect() as db:
        query = select(payout_calculations).where(
            payout_calculations.c.claim_id == claim_id
        )
        return list(db.execute(query))


def test_a_send_back_keeps_the_decision_with_its_note(client, agent_calls):
    held(client)
    kept = client.get("/api/claims/CLM-1010").json()["decision"]
    del kept["signed_off_by"], kept["signed_off_at"]
    found = send_back(client, "CLM-1010").json()
    assert (found["status"], found["decision"]) == ("sent_back", None)
    [sent_back] = found["sent_back_decisions"]
    assert {k: sent_back[k] for k in kept} == kept
    assert sent_back["calculation"]["payout"] == 1350.0
    assert (sent_back["note"], sent_back["sent_back_by"]) == (NOTE, "Dana Whitfield")
    assert sent_back["sent_back_at"]
    assert calculations("CLM-1010") == []
    assert found["attempts"] == 0
    steps = client.get("/api/claims/CLM-1010/steps").json()
    assert steps[-1]["kind"] == "sent_back"
    assert json.loads(steps[-1]["content"]) == {"note": NOTE, "by": "Dana Whitfield"}
    assert agent_calls == [RESUME]


def test_a_send_back_asks_the_agent_once_it_is_committed(client, monkeypatch):
    heard = []

    def read_when_called(request):
        with engine().connect() as db:
            heard.append(find_claim(db, "CLM-1010"))
        return httpx.Response(200, json={"accepted": True})

    monkeypatch.setattr(agent_service, "client", agent_client(read_when_called))
    held(client)
    send_back(client, "CLM-1010")
    [found] = heard
    assert found["status"] == "sent_back"
    assert len(found["sent_back_decisions"]) == 1


def test_a_claim_with_no_send_back_has_none(client):
    assert client.get("/api/claims/CLM-1001").json()["sent_back_decisions"] == []


def test_the_app_alone_records_a_send_backs_step(client):
    step = {"kind": "sent_back", "content": "{}"}
    assert client.post("/api/claims/CLM-1001/steps", json=step).status_code == 422


@pytest.mark.parametrize("answer", [unreachable, refusing, failing, slow])
def test_a_send_back_stands_whatever_happens_to_its_call(
    client, monkeypatch, caplog, answer
):
    monkeypatch.setattr(agent_service, "client", agent_client(answer))
    held(client)
    with caplog.at_level(logging.WARNING):
        response = send_back(client, "CLM-1010")
    assert response.status_code == 200
    assert response.json()["status"] == "sent_back"
    assert "CLM-1010" in caplog.text


def test_a_send_back_needs_a_handler_who_can_sign_off(client, agent_calls):
    held(client)
    response = send_back(client, "CLM-1010", headers=signed_in_as(PRIYA))
    assert response.status_code == 403
    assert client.get("/api/claims/CLM-1010").json()["status"] == "waiting_for_sign_off"
    assert agent_calls == []


def test_a_send_back_needs_a_sign_in(client):
    held(client)
    anonymous = TestClient(app, headers=AGENT)
    assert send_back(anonymous, "CLM-1010").status_code == 401


def test_a_send_back_needs_a_claim_waiting_for_sign_off(client, agent_calls):
    response = send_back(client, "CLM-1001")
    assert response.status_code == 409
    assert response.json() == {
        "detail": "Claim CLM-1001 is waiting, not waiting_for_sign_off"
    }
    assert send_back(client, "CLM-9999").status_code == 404
    assert agent_calls == []


def test_a_send_back_refuses_an_evaluations_copy(client, agent_calls):
    open_evaluation(client, tiny=True)
    body = {"thread_id": "t-1", "run_id": "eval-1"}
    client.post("/api/claims/CLM-1020-E2/start", json=body)
    decide(client, "CLM-1020-E2", payout=2000)
    response = send_back(client, "CLM-1020-E2")
    assert response.status_code == 409
    assert response.json() == {
        "detail": "Claim CLM-1020-E2 is a copy for an evaluation, "
        "which nobody signs off"
    }
    assert agent_calls == []


@pytest.mark.parametrize("note", ["", "x" * 1001])
def test_a_send_back_needs_a_note_of_1_to_1000_characters(client, note):
    held(client)
    assert send_back(client, "CLM-1010", note).status_code == 422
    assert send_back(client, "CLM-1010", "x" * 1000).status_code == 200


def test_a_sign_off_and_a_send_back_at_once_go_through_once(client):
    held(client)
    together = threading.Barrier(2)
    answers = {}

    def answer(kind, act):
        handler = TestClient(app, headers=signed_in_as(DANA) | AGENT)
        together.wait()
        answers[kind] = act(handler, "CLM-1010").status_code

    threads = [
        threading.Thread(target=answer, args=("sign_off", sign_off)),
        threading.Thread(target=answer, args=("send_back", send_back)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(answers.values()) == [200, 409]
    found = client.get("/api/claims/CLM-1010").json()
    if answers["sign_off"] == 200:
        assert found["payment"]
        assert found["sent_back_decisions"] == []
    else:
        assert found["payment"] is None
        assert len(found["sent_back_decisions"]) == 1


def test_a_sent_back_claim_is_taken_once(client):
    held(client)
    thread_id = client.get("/api/claims/CLM-1010").json()["thread_id"]
    send_back(client, "CLM-1010")
    taken = take(client, "CLM-1010", "run-1")
    assert taken.status_code == 200
    found = taken.json()
    assert (found["status"], found["run_id"]) == ("in_progress", "run-1")
    assert (found["thread_id"], found["attempts"]) == (thread_id, 0)
    again = take(client, "CLM-1010")
    assert again.status_code == 409
    assert again.json() == {"detail": "Claim CLM-1010 is in_progress, not sent_back"}


def test_take_needs_a_sent_back_claim_and_the_agents_key(client):
    assert take(client, "CLM-1001").status_code == 409
    held(client)
    send_back(client, "CLM-1010")
    refused = take(client, "CLM-1010", headers={"X-API-Key": ""})
    assert refused.status_code == 401
    assert client.get("/api/claims/CLM-1010").json()["status"] == "sent_back"


def test_two_takes_at_once_give_the_claim_to_one(client):
    held(client)
    send_back(client, "CLM-1010")
    together = threading.Barrier(2)
    answers = []

    def take_it(run_id):
        agent = TestClient(app, headers=AGENT)
        together.wait()
        answers.append(take(agent, "CLM-1010", run_id).status_code)

    threads = [threading.Thread(target=take_it, args=(r,)) for r in ["run-1", None]]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(answers) == [200, 409]


def test_two_starts_at_once_give_the_claim_to_one(client):
    together = threading.Barrier(2)
    answers = []

    def start_it(thread_id):
        agent = TestClient(app, headers=AGENT)
        together.wait()
        body = {"thread_id": thread_id, "run_id": "run-1"}
        answers.append(agent.post("/api/claims/CLM-1001/start", json=body).status_code)

    threads = [threading.Thread(target=start_it, args=(t,)) for t in ["t-1", "t-2"]]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(answers) == [200, 409]


def heard(claim_id, minutes_ago):
    at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    with engine().begin() as db:
        db.execute(
            update(claims)
            .where(claims.c.claim_id == claim_id)
            .values(resume_heard_at=at.isoformat(timespec="seconds"))
        )


def test_a_resume_holds_its_claim_and_tells_the_app(client):
    held(client)
    send_back(client, "CLM-1010")
    assert take(client, "CLM-1010").json()["resume_heard_at"]
    heard("CLM-1010", 6)
    beat = client.post("/api/claims/CLM-1010/heartbeat")
    assert beat.status_code == 200
    told = datetime.fromisoformat(beat.json()["resume_heard_at"])
    assert datetime.now(UTC) - told < timedelta(minutes=1)


def test_a_heartbeat_needs_the_agents_key(client):
    anonymous = TestClient(app, headers=signed_in_as(DANA))
    assert anonymous.post("/api/claims/CLM-1001/heartbeat").status_code == 401


def claims_to_work(client):
    return client.get("/api/runs/run-1/claims-to-work").json()


def test_a_dispatch_works_sent_back_claims_but_not_one_a_resume_holds(client):
    held(client, "CLM-1010")
    send_back(client, "CLM-1010")
    held(client, "CLM-1011", payout=1150.0)
    send_back(client, "CLM-1011")
    take(client, "CLM-1011")
    listed = claims_to_work(client)
    assert "CLM-1010" in listed
    assert "CLM-1011" not in listed
    heard("CLM-1011", 6)
    assert "CLM-1011" in claims_to_work(client)


def test_a_dispatchs_summary_counts_a_sent_back_claim_as_unfinished(client):
    held(client)
    send_back(client, "CLM-1010")
    client.put("/api/runs/run-1/claims", json={"claim_ids": ["CLM-1010"]})
    summary = client.post("/api/runs/run-1/finish").json()["summary"]
    assert summary["unfinished"] == ["CLM-1010"]
