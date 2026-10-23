import pytest


def test_list_claims(client):
    claims = client.get("/api/claims").json()
    assert len(claims) == 25
    assert [c["claim_id"] for c in claims] == sorted(c["claim_id"] for c in claims)
    assert {c["status"] for c in claims} == {"waiting"}
    assert claims[0] == {
        "claim_id": "CLM-1001",
        "customer_name": "Maya Patel",
        "claim_type": "trip_delay",
        "summary": "Flight home canceled by the airline, rebooked the next morning",
        "amount_claimed": 420.0,
        "submitted_on": "2026-06-24",
        "status": "waiting",
        "decision": None,
        "payout": None,
    }


def test_get_claim(client):
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["story"].startswith("My flight home from Rome")
    assert len(claim["items"]) == 3
    assert len(claim["documents"]) == 4
    assert claim["status"] == "waiting"


def test_get_policy(client):
    policy = client.get("/api/policies/POL-2001").json()
    assert policy["plan"] == "premium"
    assert policy["add_ons"] == []
    assert policy["trip"]["destination"] == "Rome, Italy"
    assert policy["trip"]["returns_on"] == "2026-06-18"


def test_get_claim_history(client):
    history = client.get("/api/customers/CUS-3001/claims").json()
    assert [c["claim_id"] for c in history["previous_claims"]] == ["CLM-0412"]
    assert not {"email", "phone", "address", "date_of_birth"} & history.keys()


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("/api/claims/CLM-9999", "Claim CLM-9999 not found"),
        ("/api/policies/POL-9999", "Policy POL-9999 not found"),
        ("/api/customers/CUS-9999/claims", "Customer CUS-9999 not found"),
    ],
)
def test_unknown_ids(client, path, message):
    response = client.get(path)
    assert response.status_code == 404
    assert response.json() == {"detail": message}
