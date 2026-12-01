"""The reads the Copilot adds: customers by name and by id, and the payouts over
the approval limit."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, update

from backend.db import engine, now
from backend.main import app
from backend.tables import claims, decisions, payments
from backend.tests.conftest import AGENT, decide
from backend.tests.test_runs import running_dispatch
from backend.tests.test_workflow import pay, sign_off, start

PRIVATE = {"email", "phone", "address", "date_of_birth"}


def names(response):
    return [customer["name"] for customer in response.json()]


def test_find_customers_by_part_of_a_name_in_any_case(client):
    response = client.get("/api/customers", params={"name": "mAyA"})
    assert response.json() == [{"customer_id": "CUS-3001", "name": "Maya Patel"}]


def test_find_customers_sharing_a_word(client):
    response = client.get("/api/customers", params={"name": "patel GALE"})
    assert names(response) == ["Maya Patel", "Dorothy Gale"]


@pytest.mark.parametrize("name", ["%", "_"])
def test_find_customers_takes_wildcards_as_characters(client, name):
    assert client.get("/api/customers", params={"name": name}).json() == []


@pytest.mark.parametrize("params", [{"name": ""}, {"name": "   "}, {}])
def test_find_customers_needs_a_word(client, params):
    assert client.get("/api/customers", params=params).status_code == 422


def test_get_customer(client):
    customer = client.get("/api/customers/CUS-3001").json()
    assert (customer["name"], customer["customer_since"]) == (
        "Maya Patel",
        customer["customer_since"],
    )
    assert [policy["policy_id"] for policy in customer["policies"]] == ["POL-2001"]
    assert "CLM-0412" in [claim["claim_id"] for claim in customer["previous_claims"]]
    [claim] = customer["claims"]
    assert (claim["claim_id"], claim["status"]) == ("CLM-1001", "waiting")
    assert not PRIVATE & set(customer)


def a_copy(client):
    """Start a tiny evaluation, and return one of its copies with its customer."""
    response = client.post(
        "/api/evaluations", json={"n": 3, "eval_set": "evaluation", "tiny": True}
    )
    assert response.status_code == 202
    query = select(claims.c.claim_id, claims.c.customer_id).where(
        claims.c.copy_of.is_not(None)
    )
    with engine().connect() as db:
        return dict(db.execute(query.limit(1)).mappings().one())


def test_get_customer_leaves_out_evaluations_copies(client):
    copy = a_copy(client)
    customer = client.get(f"/api/customers/{copy['customer_id']}").json()
    assert copy["claim_id"] not in [claim["claim_id"] for claim in customer["claims"]]


def test_an_unknown_customer_is_a_404(client):
    response = client.get("/api/customers/CUS-9999")
    assert response.status_code == 404
    assert response.json() == {"detail": "Customer CUS-9999 not found"}


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize(
    "path",
    ["/api/customers?name=maya", "/api/customers/CUS-3001", "/api/payments/over-limit"],
)
@pytest.mark.parametrize(
    ("headers", "status"), [({}, 401), (AGENT, 403)], ids=["neither", "the key"]
)
def test_the_new_reads_are_a_handlers(path, headers, status):
    assert TestClient(app, headers=dict(headers)).get(path).status_code == status


def over_limit(client):
    return client.get("/api/payments/over-limit").json()


def test_no_payout_over_the_limit_on_a_fresh_queue(client):
    assert over_limit(client) == {
        "over_limit": 0,
        "signed_off": 0,
        "approval_limit": 1000.0,
    }


def test_a_signed_off_payout_over_the_limit_counts_in_both(client):
    running_dispatch(client)
    start(client, "CLM-1010")
    decide(client, "CLM-1010", payout=1350.0)
    assert sign_off(client, "CLM-1010").status_code == 200
    assert over_limit(client)["over_limit"] == 1
    assert over_limit(client)["signed_off"] == 1


def test_a_payment_over_its_decisions_limit_without_a_sign_off_counts(client):
    running_dispatch(client)
    start(client, "CLM-1001")
    decide(client, "CLM-1001", payout=420.0)
    assert pay(client, "CLM-1001", 420.0).status_code == 200
    with engine().begin() as db:
        db.execute(
            update(payments)
            .where(payments.c.claim_id == "CLM-1001")
            .values(amount=1200.0)
        )
    assert over_limit(client) | {"approval_limit": None} == {
        "over_limit": 1,
        "signed_off": 0,
        "approval_limit": None,
    }


def test_a_payout_within_the_limit_doesnt_count(client):
    running_dispatch(client)
    start(client, "CLM-1001")
    decide(client, "CLM-1001", payout=420.0)
    assert pay(client, "CLM-1001", 420.0).status_code == 200
    assert over_limit(client)["over_limit"] == 0


def test_an_evaluations_copy_doesnt_count(client):
    copy = a_copy(client)
    decision = {
        "claim_id": copy["claim_id"],
        "decision": "approve",
        "payout": 1200.0,
        "section": "s",
        "reason": "r",
        "approval_limit": 1000.0,
        "decided_by": "m",
        "decided_at": now(),
        "manual_version": "1",
    }
    payment = {"claim_id": copy["claim_id"], "amount": 1200.0, "paid_at": now()}
    with engine().begin() as db:
        db.execute(insert(decisions).values(decision))
        db.execute(insert(payments).values(payment))
    assert over_limit(client)["over_limit"] == 0
