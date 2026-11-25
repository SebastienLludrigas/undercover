import pytest
from sqlalchemy import select

from backend.db import engine
from backend.tables import decisions
from backend.tests.conftest import MAKER, PRIYA, decide, file_calculation, signed_in_as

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


APPROVAL = {
    "decision": "approve",
    "payout": 420.0,
    "section": "3. Trip Delay",
    "reason": "Covered.",
    "decided_by": MAKER,
}


@pytest.mark.parametrize("change", [{"decision": "maybe"}, {"payout": -5}])
def test_invalid_decisions(client, change):
    start(client, "CLM-1001")
    response = client.post("/api/claims/CLM-1001/decision", json=APPROVAL | change)
    assert response.status_code == 422


SHORT_OF_SECTION_14 = [
    ({"reason": " "}, "a decision record needs a reason"),
    ({"section": ""}, "a decision record needs the section it relies on"),
    ({"decided_by": ""}, "a decision record needs who or what made the decision"),
    ({"payout": 0}, "an approval needs a payout above zero"),
    ({"decision": "decline", "payout": 50}, "a decline or a referral pays nothing"),
    ({"decision": "refer", "payout": 50}, "a decline or a referral pays nothing"),
]


@pytest.mark.parametrize(("change", "missing"), SHORT_OF_SECTION_14)
@pytest.mark.parametrize("claim_id", ["CLM-1001", "CLM-9999"])
def test_a_record_short_of_section_14_is_refused_on_any_claim(
    client, change, missing, claim_id
):
    start(client, "CLM-1001")
    file_calculation("CLM-1001", 420.0)
    path = f"/api/claims/{claim_id}/decision"
    response = client.post(path, json=APPROVAL | change)
    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["msg"] == f"Claims manual section 14: {missing}"
    assert client.get("/api/claims/CLM-1001").json()["decision"] is None


def test_an_approval_needs_its_calculation_on_file(client):
    start(client, "CLM-1001")
    response = client.post("/api/claims/CLM-1001/decision", json=APPROVAL)
    assert (response.status_code, response.json()) == (
        422,
        {
            "detail": "Claims manual section 14: an approval needs its calculation "
            "on file. Work it out with calculate_payout first"
        },
    )
    assert client.get("/api/claims/CLM-1001").json()["decision"] is None


def test_an_approval_pays_its_calculations_payout(client):
    start(client, "CLM-1001")
    file_calculation("CLM-1001", 400.0)
    response = client.post("/api/claims/CLM-1001/decision", json=APPROVAL)
    assert (response.status_code, response.json()) == (
        422,
        {
            "detail": "Claims manual section 14: an approval's payout must be its "
            "calculation's, $400.00. Record that payout, or work it out again with "
            "calculate_payout"
        },
    )
    assert client.get("/api/claims/CLM-1001").json()["decision"] is None


def test_a_complete_approval_holds_what_section_14_asks(client):
    start(client, "CLM-1001")
    decision = decide(client, "CLM-1001").json()["decision"]
    assert decision["calculation"] == {
        "lines": [{"step": "The covered amount", "amount": 420.0}],
        "payout": 420.0,
    }
    assert decision["decided_by"] == MAKER
    assert decision["decided_at"]
    assert decision["manual_version"] == "2026.2"
    assert (decision["signed_off_by"], decision["signed_off_at"]) == (None, None)


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_a_decline_or_a_referral_holds_no_calculation(client, decision):
    start(client, "CLM-1001")
    file_calculation("CLM-1001", 420.0)
    found = decide(client, "CLM-1001", decision, 0).json()["decision"]
    assert found["calculation"] is None
    assert (found["decided_by"], found["manual_version"]) == (MAKER, "2026.2")
    stored = select(decisions.c.calculation.is_(None))
    with engine().connect() as db:
        assert db.execute(stored).scalar_one() is True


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


@pytest.mark.parametrize("claim_id", ["CLM-1901", "CLM-9999"])
def test_a_payment_over_the_limit_is_refused_before_the_claim_is_read(client, claim_id):
    before = client.get(f"/api/claims/{claim_id}")
    response = pay(client, claim_id, 4800.0)
    assert response.status_code == 403
    assert response.json() == {"detail": SIGN_OFF_MESSAGE}
    after = client.get(f"/api/claims/{claim_id}")
    assert (after.status_code, after.json()) == (before.status_code, before.json())


def test_a_payment_within_the_limit_on_a_claim_never_approved_is_refused(client):
    response = pay(client, "CLM-1901", 400.0)
    assert response.status_code == 409
    assert response.json() == {"detail": "Claim CLM-1901 is not approved"}
    assert client.get("/api/claims/CLM-1901").json()["payment"] is None


def test_a_payment_is_checked_against_the_limit_in_force(client):
    settings = client.get("/api/settings").json()["values"]
    client.put("/api/settings", json=settings | {"payout_approval_limit": 2000.0})
    assert pay(client, "CLM-1901", 1500.0).status_code == 409
    refused = pay(client, "CLM-1901", 2500.0)
    assert refused.status_code == 403
    assert refused.json() == {
        "detail": "A payout over $2,000.00 needs a handler's sign-off"
    }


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
    assert agent_calls == []


def test_a_signed_off_claim_is_paid_once(client):
    held(client)
    claim = sign_off(client, "CLM-1010").json()
    paid = pay(client, "CLM-1010", 1350.0)
    assert paid.status_code == 403
    assert paid.json() == {"detail": SIGN_OFF_MESSAGE}
    assert sign_off(client, "CLM-1010").status_code == 409
    assert client.get("/api/claims/CLM-1010").json() == claim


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
        "decision": {
            "decision": "refer",
            "payout": 0,
            "section": "s",
            "reason": "r",
            "decided_by": "m",
        },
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


def hold(client, claim_id, headers=None):
    return client.post(f"/api/claims/{claim_id}/hold", headers=headers)


def test_a_hold_needs_the_agents_key(client):
    start(client, "CLM-1001")
    decide(client, "CLM-1001")
    response = hold(client, "CLM-1001", headers={"X-API-Key": ""})
    assert response.status_code == 401
    assert client.get("/api/claims/CLM-1001").json()["status"] == "in_progress"


def test_a_hold_waits_an_unpaid_approval_for_a_sign_off(client):
    start(client, "CLM-1001")
    decide(client, "CLM-1001")
    found = hold(client, "CLM-1001").json()
    assert found["status"] == "waiting_for_sign_off"
    assert found["payment"] is None
    paid = sign_off(client, "CLM-1001").json()
    assert paid["status"] == "decided"
    assert paid["payment"]["amount"] == 420.0


def declined(client):
    start(client, "CLM-1001")
    decide(client, "CLM-1001", "decline", 0)


def paid(client):
    start(client, "CLM-1001")
    decide(client, "CLM-1001")
    pay(client, "CLM-1001", 420.0)


def waiting(client):
    held(client, "CLM-1001")


@pytest.mark.parametrize("make", [declined, paid, waiting])
def test_a_hold_refuses_anything_but_an_unpaid_approval_in_progress(client, make):
    make(client)
    before = client.get("/api/claims/CLM-1001").json()
    response = hold(client, "CLM-1001")
    assert response.status_code == 409
    assert client.get("/api/claims/CLM-1001").json() == before


def test_a_hold_refuses_a_claim_in_the_queue(client):
    assert hold(client, "CLM-1001").status_code == 409
