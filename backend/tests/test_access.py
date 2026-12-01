"""Who may call each operation: anyone, the agent with its API key, either the
agent or a signed-in handler, or a signed-in handler alone."""

import re

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.tests.conftest import AGENT, API_KEY, DANA, decide, signed_in_as
from backend.tests.test_rounds import CHANGE, ROUND, open_round, propose
from backend.tests.test_runs import running_dispatch
from backend.tests.test_settings import VALUES

ANYONE = ["health"]

AGENT_KEY = [
    "calculate_payout",
    "get_current_version",
    "get_version",
    "record_model_call",
    "record_work_time",
    "get_results",
    "record_verdict",
    "start_claim",
    "fail_claim",
    "record_step",
    "record_decision",
    "pay_claim",
    "hold_for_sign_off",
    "take_sent_back_claim",
    "resume_heartbeat",
    "run_heartbeat",
    "list_claims_to_work",
    "record_run_claims",
    "stop_run",
    "finish_run",
    "open_evaluation",
    "round_heartbeat",
    "get_round",
    "record_improver_call",
    "finish_round",
    "stop_working_round",
    "record_proposal",
    "get_current_recipe",
]

EITHER = ["get_claim", "get_policy", "get_claim_history", "get_agent_api", "get_run"]

HANDLER = [
    "list_claims",
    "find_customers",
    "get_customer",
    "count_payouts_over_limit",
    "list_steps",
    "list_handlers",
    "get_signed_in_handler",
    "get_latest_dispatch",
    "list_evaluations",
    "get_evaluation",
    "get_configuration",
    "get_settings",
    "list_rounds",
    "list_recipes",
    "start_dispatch",
    "start_evaluation",
    "sign_off_claim",
    "send_back_claim",
    "start_round",
    "stop_round",
    "decide_proposal",
    "change_settings",
    "list_conversations",
    "get_conversation",
    "start_conversation",
    "send_message",
    "answer_confirmation",
    "record_copilot_step",
    "pause_turn",
    "finish_turn",
    "fail_turn",
]


def operations() -> list[tuple[str, str, str]]:
    """Each operation in the app: its id, method and path, with every path
    parameter filled in."""
    return [
        (operation["operationId"], method.upper(), re.sub(r"\{\w+\}", "1", path))
        for path, item in app.openapi()["paths"].items()
        for method, operation in item.items()
    ]


ROUTES = {operation_id: (method, path) for operation_id, method, path in operations()}

SHARED_READS = [
    "/api/claims/CLM-1001",
    "/api/policies/POL-2001",
    "/api/customers/CUS-3001/claims",
    "/api/runs/run-1",
]

DECISION = {
    "decision": "refer",
    "payout": 0.0,
    "section": "s",
    "reason": "r",
    "decided_by": "m",
}


def test_every_operation_has_exactly_one_kind_of_caller():
    listed = ANYONE + AGENT_KEY + EITHER + HANDLER
    assert sorted(listed) == sorted(operation_id for operation_id, *_ in operations())


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize("operation", AGENT_KEY)
def test_an_agents_operation_refuses_a_handler_without_the_key(operation):
    method, path = ROUTES[operation]
    response = TestClient(app).request(method, path, headers=signed_in_as(DANA))
    assert response.status_code == 401
    assert response.json() == {"detail": "This needs the agent's API key"}


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize("operation", HANDLER)
def test_a_handlers_operation_refuses_anyone_not_signed_in(operation):
    method, path = ROUTES[operation]
    response = TestClient(app).request(method, path)
    assert response.status_code == 401
    assert response.json() == {"detail": "Please sign in"}


KEY_REFUSED = {"detail": "The agent's key can't stand in for a handler"}


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize("operation", HANDLER)
@pytest.mark.parametrize(
    "headers", [AGENT, signed_in_as(DANA) | AGENT], ids=["the key", "both"]
)
def test_a_handlers_operation_refuses_the_agents_key(operation, headers):
    method, path = ROUTES[operation]
    response = TestClient(app, headers=headers).request(method, path)
    assert response.status_code == 403
    assert response.json() == KEY_REFUSED


@pytest.fixture
def in_progress(client):
    """Start CLM-1001, in no run."""
    body = {"thread_id": "t-1", "run_id": None}
    client.post("/api/claims/CLM-1001/start", json=body)


@pytest.mark.usefixtures("in_progress")
@pytest.mark.parametrize(
    "headers", [{}, {"X-API-Key": "wrong"}], ids=["no key", "wrong key"]
)
def test_recording_a_decision_needs_the_agents_key(client, headers):
    response = TestClient(app).post(
        "/api/claims/CLM-1001/decision", json=DECISION, headers=headers
    )
    assert response.status_code == 401
    assert client.get("/api/claims/CLM-1001").json()["decision"] is None


@pytest.mark.usefixtures("in_progress")
def test_the_agents_key_records_a_decision(client):
    response = TestClient(app, headers=AGENT).post(
        "/api/claims/CLM-1001/decision", json=DECISION
    )
    assert response.status_code == 200
    assert client.get("/api/claims/CLM-1001").json()["status"] == "decided"


CALLERS = {"the key": AGENT, "Dana's sign-in": signed_in_as(DANA)}

NEITHER = {"neither": {}, "a wrong key": {"X-API-Key": "wrong"}}


@pytest.fixture
def a_run(client):
    """A running dispatch, run-1, for the shared read of a run."""
    running_dispatch(client)


@pytest.mark.usefixtures("a_run")
@pytest.mark.parametrize("path", SHARED_READS)
@pytest.mark.parametrize("headers", CALLERS.values(), ids=CALLERS)
def test_a_shared_read_takes_the_key_or_a_handler(path, headers):
    assert TestClient(app, headers=headers).get(path).status_code == 200


@pytest.mark.usefixtures("a_run")
@pytest.mark.parametrize("path", SHARED_READS)
@pytest.mark.parametrize("headers", NEITHER.values(), ids=NEITHER)
def test_a_shared_read_refuses_neither(path, headers):
    response = TestClient(app, headers=headers).get(path)
    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in, or send the agent's API key"}


@pytest.fixture
def waiting(client):
    """Hold CLM-1010's payout of $1,350.00 for a sign-off, and open a round with a
    proposal waiting for a handler."""
    running_dispatch(client)
    start = {"thread_id": "t-1", "run_id": "run-1"}
    client.post("/api/claims/CLM-1010/start", json=start)
    decide(client, "CLM-1010", payout=1350.0)
    open_round(client)
    propose(client)


ACTIONS = {
    "sign_off_claim": ("POST", "/api/claims/CLM-1010/sign-off", None),
    "start_dispatch": ("POST", "/api/dispatches", {"n": 3}),
    "start_evaluation": (
        "POST",
        "/api/evaluations",
        {"n": 3, "eval_set": "evaluation", "tiny": True},
    ),
    "start_round": ("POST", "/api/rounds", None),
    "stop_round": ("POST", f"/api/rounds/{ROUND}/stop", None),
    "decide_proposal": (
        "POST",
        f"/api/rounds/{ROUND}/proposals/1/decision",
        {"decision": "approve", "reason": ""},
    ),
    "change_settings": ("PUT", "/api/settings", VALUES | {"round_claim_agents": 5}),
}


def everything(client):
    """What a handler's action could change: the queue, the held claim, the
    settings and the rounds."""
    paths = ["/api/claims", "/api/claims/CLM-1010", "/api/settings", "/api/rounds"]
    return [client.get(path).json() for path in paths]


@pytest.mark.usefixtures("waiting")
@pytest.mark.parametrize("action", ACTIONS)
def test_the_key_never_stands_in_for_a_handler(client, agent_calls, action):
    before = everything(client)
    method, path, body = ACTIONS[action]
    response = TestClient(app, headers=AGENT).request(method, path, json=body)
    assert response.status_code == 403
    assert response.json() == KEY_REFUSED
    assert everything(client) == before
    assert agent_calls == []


@pytest.mark.parametrize("setting", [None, ""], ids=["unset", "empty"])
def test_without_the_key_set_handlers_work_and_the_agents_routes_refuse(
    client, monkeypatch, setting
):
    if setting is None:
        monkeypatch.delenv("UNDERCOVER_API_KEY")
    else:
        monkeypatch.setenv("UNDERCOVER_API_KEY", setting)
    anyone = TestClient(app)
    assert anyone.get("/api/health").status_code == 200
    dana = TestClient(app, headers=signed_in_as(DANA))
    assert len(dana.get("/api/claims").json()) == 26
    for operation in AGENT_KEY:
        method, path = ROUTES[operation]
        for key in [API_KEY, ""]:
            response = anyone.request(method, path, headers={"X-API-Key": key})
            assert response.status_code == 401, (operation, key)


@pytest.mark.usefixtures("client")
def test_a_key_outside_ascii_is_refused():
    headers = {b"X-API-Key": "clé-de-l-agent".encode()}
    response = TestClient(app).get("/api/versions/current", headers=headers)
    assert response.status_code == 401


def test_the_agents_key_alone_starts_no_round_and_records_no_review(client):
    agent = TestClient(app, headers=AGENT)
    assert agent.post("/api/rounds").status_code == 403
    open_round(client)
    proposal = agent.post(f"/api/improver/rounds/{ROUND}/proposals", json=CHANGE)
    path = f"/api/rounds/{ROUND}/proposals/{proposal.json()['proposal_id']}/decision"
    review = {"decision": "reject", "reason": "Not that."}
    assert agent.post(path, json=review).status_code == 403
    assert client.get("/api/rounds").json()[0]["proposals"][0]["status"] == "waiting"
