import httpx
import pytest

from backend import agent_service
from backend.tests.conftest import PRIYA, agent_client, signed_in_as

SIGN_OFF_MESSAGE = "A payout over $1,000.00 needs a handler's sign-off"


@pytest.fixture(autouse=True)
def run(client):
    """Open a dispatch."""
    client.post(
        "/api/runs/dispatches",
        json={"run_id": "run-1", "n": 3, "model": "m", "reasoning_effort": "low"},
    )


def start(client, claim_id):
    body = {"thread_id": "t-1", "run_id": "run-1"}
    return client.post(f"/api/claims/{claim_id}/start", json=body)


def decide(client, claim_id, decision="approve", payout=420.0):
    body = {
        "decision": decision,
        "payout": payout,
        "section": "3. Trip Delay",
        "reason": "The delay was covered.",
    }
    return client.post(f"/api/claims/{claim_id}/decision", json=body)


def pay(client, claim_id, amount):
    return client.post(f"/api/claims/{claim_id}/payment", json={"amount": amount})


def sign_off(client, claim_id, headers=None):
    return client.post(f"/api/claims/{claim_id}/sign-off", headers=headers)


def held(client, claim_id="CLM-1010", payout=1350.0):
    start(client, claim_id)
    return decide(client, claim_id, payout=payout)


def test_start_claim(client):
    response = start(client, "CLM-1001")
    assert response.json()["status"] == "in_progress"
    assert response.json()["thread_id"] == "t-1"
    second = start(client, "CLM-1001")
    assert second.status_code == 409
    assert second.json() == {"detail": "Claim CLM-1001 is in_progress, not waiting"}


@pytest.mark.parametrize(
    "body", [{"thread_id": "", "run_id": None}, {"thread_id": "t-1"}]
)
def test_start_needs_a_thread_id_and_a_run_id(client, body):
    response = client.post("/api/claims/CLM-1001/start", json=body)
    assert response.status_code == 422


def test_steps_in_order(client):
    for kind, content in [("tool_call", "get_claim"), ("message", "Done")]:
        body = {"kind": kind, "content": content}
        assert client.post("/api/claims/CLM-1001/steps", json=body).status_code == 200
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [(s["kind"], s["content"]) for s in steps] == [
        ("tool_call", "get_claim"),
        ("message", "Done"),
    ]
    assert all(s["created_at"] for s in steps)


def test_step_kind_is_checked(client):
    body = {"kind": "thought", "content": "Hmm"}
    assert client.post("/api/claims/CLM-1001/steps", json=body).status_code == 422


def test_decision_needs_a_claim_in_progress(client):
    response = decide(client, "CLM-1001")
    assert response.status_code == 409
    assert response.json() == {"detail": "Claim CLM-1001 is waiting, not in_progress"}


@pytest.mark.parametrize(
    "change",
    [
        {"decision": "approve", "payout": 0},
        {"decision": "decline", "payout": 50},
        {"decision": "maybe"},
        {"payout": -5},
        {"section": ""},
        {"reason": ""},
    ],
)
def test_invalid_decisions(client, change):
    start(client, "CLM-1001")
    body = {
        "decision": "approve",
        "payout": 420.0,
        "section": "3. Trip Delay",
        "reason": "Covered.",
        **change,
    }
    response = client.post("/api/claims/CLM-1001/decision", json=body)
    assert response.status_code == 422


def test_an_approval_within_the_limit_is_in_progress_until_paid(client):
    start(client, "CLM-1001")
    claim = decide(client, "CLM-1001").json()
    assert claim["status"] == "in_progress"
    assert claim["decision"]["payout"] == 420.0
    paid = pay(client, "CLM-1001", 420.0)
    assert paid.status_code == 200
    assert paid.json()["status"] == "decided"
    assert paid.json()["payment"]["amount"] == 420.0
    assert paid.json()["payment"]["signed_off_by"] is None


def test_the_same_payment_twice_counts_as_done(client):
    start(client, "CLM-1001")
    decide(client, "CLM-1001")
    first = pay(client, "CLM-1001", 420.0).json()
    again = pay(client, "CLM-1001", 420.0)
    assert again.status_code == 200
    assert again.json() == first
    other = pay(client, "CLM-1001", 400.0)
    assert other.status_code == 409
    assert other.json() == {"detail": "Claim CLM-1001 is already paid"}


def test_the_same_decision_twice_counts_as_done(client):
    start(client, "CLM-1001")
    first = decide(client, "CLM-1001").json()
    again = decide(client, "CLM-1001")
    assert again.status_code == 200
    assert again.json() == first


def test_a_different_decision_is_refused(client):
    start(client, "CLM-1001")
    first = decide(client, "CLM-1001").json()
    response = decide(client, "CLM-1001", "decline", 0)
    assert response.status_code == 409
    assert response.json() == {
        "detail": "Claim CLM-1001 already has a decision: approve $420.00"
    }
    assert client.get("/api/claims/CLM-1001").json() == first


def test_a_claim_with_a_decision_cannot_fail(client):
    start(client, "CLM-1001")
    first = decide(client, "CLM-1001").json()
    response = client.post("/api/claims/CLM-1001/failure", json={"error": "e"})
    assert response.status_code == 409
    assert response.json() == {"detail": "Claim CLM-1001 has a decision"}
    assert client.get("/api/claims/CLM-1001").json() == first
    assert client.get("/api/claims/CLM-1001/steps").json() == []


def test_pay_the_wrong_amount(client):
    start(client, "CLM-1001")
    decide(client, "CLM-1001")
    response = pay(client, "CLM-1001", 400.0)
    assert response.status_code == 422
    assert response.json() == {
        "detail": "The amount must be the approved payout of $420.00"
    }
    assert client.get("/api/claims/CLM-1001").json()["payment"] is None


def test_approve_exactly_the_limit(client):
    claim = held(client, payout=1000.0).json()
    assert claim["status"] == "in_progress"
    assert pay(client, "CLM-1010", 1000.0).status_code == 200


def test_payout_over_the_limit_is_held(client):
    claim = held(client).json()
    assert claim["status"] == "waiting_for_sign_off"
    response = pay(client, "CLM-1010", 1350.0)
    assert response.status_code == 403
    assert response.json() == {"detail": SIGN_OFF_MESSAGE}
    assert client.get("/api/claims/CLM-1010").json()["payment"] is None


def test_a_sign_off_is_recorded_and_pays_nothing(client):
    held(client)
    claim = sign_off(client, "CLM-1010").json()
    assert claim["status"] == "in_progress"
    assert claim["decision"]["signed_off_by"] == "Dana Whitfield"
    assert claim["decision"]["signed_off_at"]
    assert claim["payment"] is None
    again = sign_off(client, "CLM-1010")
    assert again.status_code == 409
    assert client.get("/api/claims/CLM-1010").json() == claim


def test_a_signed_off_payout_is_paid_with_the_sign_off(client):
    held(client)
    decision = sign_off(client, "CLM-1010").json()["decision"]
    paid = pay(client, "CLM-1010", 1350.0)
    assert paid.status_code == 200
    assert paid.json()["status"] == "decided"
    assert paid.json()["payment"] == {
        "amount": 1350.0,
        "paid_at": paid.json()["payment"]["paid_at"],
        "signed_off_by": "Dana Whitfield",
        "signed_off_at": decision["signed_off_at"],
    }


def test_the_agent_is_told_once_the_sign_off_is_saved(client, monkeypatch):
    seen = []

    def service(request):
        claim = client.get("/api/claims/CLM-1010").json()
        seen.append((request.method, request.url.path, claim["decision"]))
        return httpx.Response(202)

    monkeypatch.setattr(agent_service, "client", agent_client(service))
    held(client)
    sign_off(client, "CLM-1010")
    assert [(method, path) for method, path, _ in seen] == [
        ("POST", "/claims/CLM-1010/resume")
    ]
    assert seen[0][2]["signed_off_by"] == "Dana Whitfield"


def test_the_sign_off_stands_when_the_agent_cannot_be_reached(
    client, monkeypatch, caplog
):
    def unreachable(request):
        raise httpx.ConnectError("Connection refused")

    monkeypatch.setattr(agent_service, "client", agent_client(unreachable))
    held(client)
    response = sign_off(client, "CLM-1010")
    assert response.status_code == 200
    found = client.get("/api/claims/CLM-1010").json()
    assert found["decision"]["signed_off_by"] == "Dana Whitfield"
    assert "The agent's service didn't pick up CLM-1010" in caplog.text


def test_sign_off_needs_a_held_claim(client):
    response = sign_off(client, "CLM-1001")
    assert response.status_code == 409


def test_sign_off_needs_a_handler_who_can_approve(client):
    held(client)
    response = sign_off(client, "CLM-1010", signed_in_as(PRIYA))
    assert response.status_code == 403
    assert response.json() == {
        "detail": "Priya Raman can't sign off payouts over the limit"
    }


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_declines_and_referrals_are_decided_and_unpaid(client, decision):
    start(client, "CLM-1001")
    claim = decide(client, "CLM-1001", decision, 0).json()
    assert claim["status"] == "decided"
    response = pay(client, "CLM-1001", 0)
    assert response.status_code == 409
    assert response.json() == {"detail": "Claim CLM-1001 is not approved"}


def test_list_handlers(client):
    handlers = client.get("/api/handlers").json()
    assert [h["name"] for h in handlers] == [
        "Dana Whitfield",
        "Marcus Oyelaran",
        "Priya Raman",
    ]
    assert [h["can_approve_over_limit"] for h in handlers] == [True, False, False]


@pytest.mark.parametrize(
    "path",
    [
        "/api/claims/CLM-9999/start",
        "/api/claims/CLM-9999/steps",
        "/api/claims/CLM-9999/decision",
        "/api/claims/CLM-9999/payment",
        "/api/claims/CLM-9999/sign-off",
        "/api/claims/CLM-9999/failure",
    ],
)
def test_unknown_claims(client, path):
    bodies = {
        "start": {"thread_id": "t", "run_id": "run-1"},
        "failure": {"error": "e"},
        "steps": {"kind": "message", "content": "x"},
        "decision": {"decision": "refer", "payout": 0, "section": "s", "reason": "r"},
        "payment": {"amount": 1},
        "sign-off": None,
    }
    response = client.post(path, json=bodies[path.split("/")[-1]])
    assert response.status_code == 404
    assert client.get("/api/claims/CLM-9999/steps").status_code == 404


def test_a_new_approval_limit_applies_to_the_decisions_after_it(client):
    held(client, "CLM-1010", payout=1200.0)
    settings = client.get("/api/settings").json()["values"]
    client.put("/api/settings", json=settings | {"payout_approval_limit": 1500.0})
    start(client, "CLM-1011")
    assert decide(client, "CLM-1011", payout=1200.0).json()["status"] == "in_progress"
    assert pay(client, "CLM-1011", 1200.0).status_code == 200
    first = pay(client, "CLM-1010", 1200.0)
    assert first.status_code == 403
    assert first.json() == {"detail": SIGN_OFF_MESSAGE}
