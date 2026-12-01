import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from backend.main import app
from backend.tests.conftest import AGENT, DANA, MARCUS, PRIYA, decide, signed_in_as
from backend.tests.test_runs import running_dispatch

ACTIONS = {
    "start_dispatch": ("/api/dispatches", {"n": 3}),
    "start_evaluation": (
        "/api/evaluations",
        {"n": 3, "eval_set": "evaluation", "tiny": True},
    ),
    "sign_off_claim": ("/api/claims/CLM-1010/sign-off", None),
}

NOT_SIGNED_IN = {
    "no token": {},
    "another key": signed_in_as(DANA, key=ec.generate_private_key(ec.SECP256R1())),
    "expired": signed_in_as(DANA, expires_in=-60),
    "unknown email": signed_in_as("someone@else.example"),
}


@pytest.fixture
def held(client):
    """Hold CLM-1010's payout of $1,350.00 for a sign-off."""
    running_dispatch(client)
    client.post(
        "/api/claims/CLM-1010/start", json={"thread_id": "t-1", "run_id": "run-1"}
    )
    decide(client, "CLM-1010", payout=1350.0)


@pytest.mark.usefixtures("held")
@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("headers", NOT_SIGNED_IN.values(), ids=NOT_SIGNED_IN)
def test_a_handlers_action_needs_a_valid_sign_in(client, agent_calls, action, headers):
    path, body = ACTIONS[action]
    response = TestClient(app).post(path, json=body, headers=headers)
    assert response.status_code == 401
    assert agent_calls == []
    claim = client.get("/api/claims/CLM-1010").json()
    assert claim["status"] == "waiting_for_sign_off"
    assert claim["decision"]["signed_off_by"] is None


@pytest.mark.usefixtures("held")
def test_a_sign_off_records_the_signed_in_handler(client):
    response = client.post("/api/claims/CLM-1010/sign-off")
    assert response.json()["decision"]["signed_off_by"] == "Dana Whitfield"


@pytest.mark.usefixtures("held")
def test_a_handler_who_cant_approve_over_the_limit_cant_sign_off(client, agent_calls):
    response = client.post(
        "/api/claims/CLM-1010/sign-off", headers=signed_in_as(MARCUS)
    )
    assert response.status_code == 403
    assert response.json() == {
        "detail": "Marcus Oyelaran can't sign off payouts over the limit"
    }
    claim = client.get("/api/claims/CLM-1010").json()
    assert claim["decision"]["signed_off_by"] is None
    assert agent_calls == []


def test_get_signed_in_handler(client):
    response = client.get("/api/handlers/me", headers=signed_in_as(PRIYA))
    assert response.json() == {
        "handler_id": "HND-03",
        "name": "Priya Raman",
        "role": "Claims Handler",
        "email": PRIYA,
        "can_approve_over_limit": False,
    }


def test_get_signed_in_handler_needs_a_sign_in(client):
    assert TestClient(app).get("/api/handlers/me").status_code == 401


BOTH = signed_in_as(DANA) | AGENT
"""A handler's sign-in and the agent's key on one request."""


@pytest.mark.usefixtures("held")
@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/api/settings"), ("POST", "/api/claims/CLM-1010/sign-off")],
    ids=["get_settings", "sign_off_claim"],
)
def test_the_agents_key_never_stands_in_for_a_handler(client, method, path):
    response = TestClient(app, headers=BOTH).request(method, path)
    assert response.status_code == 403
    assert response.json() == {"detail": "The agent's key can't stand in for a handler"}
    claim = client.get("/api/claims/CLM-1010").json()
    assert claim["decision"]["signed_off_by"] is None


@pytest.mark.usefixtures("client")
def test_a_request_with_the_key_is_the_agents_whatever_else_it_carries():
    headers = signed_in_as(DANA, expires_in=-60) | AGENT
    response = TestClient(app, headers=headers).get("/api/claims/CLM-1001")
    assert response.status_code == 200


@pytest.mark.usefixtures("client")
def test_a_handlers_sign_in_alone_reads_the_settings():
    response = TestClient(app, headers=signed_in_as(DANA)).get("/api/settings")
    assert response.status_code == 200
