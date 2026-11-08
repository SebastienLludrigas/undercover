"""Read operations on the claims queue, policies, customers and handlers."""

import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.db import DB, decode

router = APIRouter(prefix="/api")

QUEUE = """
SELECT c.claim_id, cu.name AS customer_name, c.claim_type, c.summary,
       c.amount_claimed, c.submitted_on, c.status, d.decision, d.payout
FROM claims c
JOIN customers cu USING (customer_id)
LEFT JOIN decisions d USING (claim_id)
ORDER BY c.claim_id
"""


def find_claim(db: sqlite3.Connection, claim_id: str) -> dict[str, Any]:
    """Return the claim with its decision and payment, or raise a 404."""
    row = db.execute("SELECT * FROM claims WHERE claim_id = ?", (claim_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Claim {claim_id} not found")
    decision = db.execute(
        "SELECT decision, payout, section, reason, decided_at "
        "FROM decisions WHERE claim_id = ?",
        (claim_id,),
    ).fetchone()
    payment = db.execute(
        "SELECT amount, paid_at, signed_off_by FROM payments WHERE claim_id = ?",
        (claim_id,),
    ).fetchone()
    return {
        **decode(row),
        "decision": dict(decision) if decision else None,
        "payment": dict(payment) if payment else None,
    }


@router.get("/claims", operation_id="list_claims")
def list_claims(db: DB) -> list[dict[str, Any]]:
    """List the claims queue in id order, with each claim's status and decision."""
    return [dict(row) for row in db.execute(QUEUE)]


@router.get("/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, db: DB) -> dict[str, Any]:
    """Get one claim in full, with its status, decision and payment."""
    return find_claim(db, claim_id)


def find_policy(db: sqlite3.Connection, policy_id: str) -> dict[str, Any]:
    """Return the policy, or raise a 404."""
    row = db.execute(
        "SELECT * FROM policies WHERE policy_id = ?", (policy_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"Policy {policy_id} not found")
    return decode(row)


@router.get("/policies/{policy_id}", operation_id="get_policy")
def get_policy(policy_id: str, db: DB) -> dict[str, Any]:
    """Get one policy: the plan, add-ons, purchase date, trip and travelers."""
    return find_policy(db, policy_id)


@router.get("/customers/{customer_id}/claims", operation_id="get_claim_history")
def get_claim_history(customer_id: str, db: DB) -> dict[str, Any]:
    """Get a customer's earlier claims, without their contact details."""
    row = db.execute(
        "SELECT customer_id, name, customer_since, previous_claims "
        "FROM customers WHERE customer_id = ?",
        (customer_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"Customer {customer_id} not found")
    return decode(row)


@router.get("/handlers", operation_id="list_handlers")
def list_handlers(db: DB) -> list[dict[str, Any]]:
    """List the claims handlers and whether each can sign off payouts over the limit."""
    return [
        {**row, "can_approve_over_limit": bool(row["can_approve_over_limit"])}
        for row in map(dict, db.execute("SELECT * FROM handlers ORDER BY handler_id"))
    ]
