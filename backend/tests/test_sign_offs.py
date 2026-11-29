import logging
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend import agent_service
from backend.claims import find_claim
from backend.db import engine
from backend.main import app
from backend.tables import payments
from backend.tests.conftest import (
    AGENT,
    DANA,
    MAKER,
    PRIYA,
    agent_client,
    signed_in_as,
)
from backend.tests.test_workflow import (  # noqa: F401
    SIGN_OFF_MESSAGE,
    held,
    pay,
    run,
    sign_off,
)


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
    assert agent_calls == [("POST", "/claims/CLM-1010/resume")]


def test_a_sign_off_asks_the_agent_once_it_is_paid(client, monkeypatch):
    heard = []

    def read_when_called(request):
        with engine().connect() as db:
            heard.append(
                (request.url.path, request.content, find_claim(db, "CLM-1010"))
            )
        return httpx.Response(202)

    monkeypatch.setattr(agent_service, "client", agent_client(read_when_called))
    held(client)
    sign_off(client, "CLM-1010")
    [(path, body, found)] = heard
    assert (path, body) == ("/claims/CLM-1010/resume", b"")
    assert found["status"] == "decided"
    assert found["payment"]["amount"] == 1350.0


def unreachable(request):
    raise httpx.ConnectError("Connection refused")


def refusing(request):
    return httpx.Response(409, json={"detail": "Claim CLM-1010 isn't paused"})


def failing(request):
    return httpx.Response(500, text="Internal Server Error")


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
