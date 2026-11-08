import json

import pytest

from backend.db import connect, db_path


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


def calculate(client, body=SUITCASE, policy_id="POL-2002"):
    return client.post(f"/api/policies/{policy_id}/payout", json=body)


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
    db = connect(db_path())
    with db:
        db.execute(
            "UPDATE settings SET value = ? WHERE key = 'payout_approval_limit'",
            (json.dumps(100.0),),
        )
    db.close()
    assert calculate(client).json()["needs_sign_off"]


def test_an_unknown_policy_is_not_found(client):
    response = calculate(client, policy_id="POL-9999")
    assert response.status_code == 404
    assert response.json() == {"detail": "Policy POL-9999 not found"}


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
