import json

import pytest
from sqlalchemy import select, update

from backend.db import engine
from backend.tables import payout_calculations, settings


def lines(*rows):
    return [
        {
            "description": description,
            "amount": amount,
            "quantity": quantity,
            "kind": "item",
            "nights": 0,
            "hours": 0,
        }
        for description, amount, quantity in rows
    ]


SUITCASE = {
    "benefit": "baggage",
    "lines": lines(("Hard-shell suitcase", 239.99, 1), ("Three T-shirts", 74.97, 3)),
    "paid_by_others": 100.0,
}


def calculate(client, body=SUITCASE, claim_id="CLM-1002"):
    return client.post(f"/api/claims/{claim_id}/payout", json=body)


def test_calculate_payout(client):
    response = calculate(client)
    assert response.status_code == 200
    assert response.json() == {
        "calculation": [
            {"step": "Hard-shell suitcase", "amount": 239.99},
            {"step": "Three T-shirts", "amount": 74.97},
            {"step": "Less what others have paid or refunded", "amount": -100.0},
            {"step": "Less the deductible", "amount": -50.0},
        ],
        "payout": 164.96,
        "needs_sign_off": False,
    }


def test_needs_sign_off_follows_the_setting(client):
    with engine().begin() as db:
        db.execute(
            update(settings)
            .where(settings.c.key == "payout_approval_limit")
            .values(value=100.0)
        )
    assert calculate(client).json()["needs_sign_off"]


def test_an_unknown_claim_is_not_found(client):
    response = calculate(client, claim_id="CLM-9999")
    assert response.status_code == 404
    assert response.json() == {"detail": "Claim CLM-9999 not found"}


def kept(claim_id="CLM-1002"):
    """The calculations kept for a claim, as attempt and payout."""
    query = select(payout_calculations).where(
        payout_calculations.c.claim_id == claim_id
    )
    with engine().connect() as db:
        rows = db.execute(query).mappings().all()
    return [(row["attempt"], row["payout"]) for row in rows]


def test_a_claims_latest_calculation_is_kept_for_its_attempt(client):
    calculate(client)
    assert kept() == [(0, 164.96)]
    calculate(client, {**SUITCASE, "paid_by_others": 0})
    assert kept() == [(0, 264.96)]
    with engine().connect() as db:
        query = select(payout_calculations.c.calculation)
        assert db.execute(query).scalar_one()[-1] == {
            "step": "Less the deductible",
            "amount": -50.0,
        }


def test_after_a_failure_the_new_attempt_has_no_calculation(client):
    client.post("/api/claims/CLM-1002/start", json={"thread_id": "t", "run_id": None})
    calculate(client)
    client.post("/api/claims/CLM-1002/failure", json={"error": "Timed out"})
    assert client.get("/api/claims/CLM-1002").json()["attempts"] == 1
    assert kept() == [(0, 164.96)]
    client.post("/api/claims/CLM-1002/start", json={"thread_id": "u", "run_id": None})
    decision = {
        "decision": "approve",
        "payout": 164.96,
        "section": "5. Baggage",
        "reason": "The bag was lost.",
        "decided_by": "UnderCover Agent, version 1",
    }
    refused = client.post("/api/claims/CLM-1002/decision", json=decision)
    assert refused.status_code == 422
    assert "calculation on file" in refused.json()["detail"]


@pytest.mark.parametrize(
    "change",
    [
        lambda line: line.update(kind="jewels"),
        lambda line: line.pop("quantity"),
        lambda line: line.update(quantity=0),
    ],
)
def test_a_bad_line_is_refused(client, change):
    body = json.loads(json.dumps(SUITCASE))
    change(body["lines"][0])
    assert calculate(client, body).status_code == 422


def test_an_unknown_benefit_is_refused(client):
    assert calculate(client, {**SUITCASE, "benefit": "pets"}).status_code == 422
