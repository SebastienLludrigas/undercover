"""Read operations on the claims queue, policies, customers and handlers."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, select

from backend.auth import SignedIn, agent_or_handler, signed_in
from backend.db import DB, all_rows, first_row
from backend.tables import (
    claims,
    customers,
    decisions,
    handlers,
    payments,
    policies,
    sent_back_decisions,
)

router = APIRouter(prefix="/api")

QUEUE = (
    select(
        claims.c.claim_id,
        customers.c.name.label("customer_name"),
        claims.c.claim_type,
        claims.c.summary,
        claims.c.amount_claimed,
        claims.c.submitted_on,
        claims.c.status,
        decisions.c.decision,
        decisions.c.payout,
    )
    .join_from(claims, customers)
    .outerjoin(decisions)
    .where(claims.c.copy_of.is_(None))
    .order_by(claims.c.claim_id)
)

DECISION = [
    decisions.c.decision,
    decisions.c.payout,
    decisions.c.section,
    decisions.c.reason,
    decisions.c.approval_limit,
    decisions.c.calculation,
    decisions.c.decided_by,
    decisions.c.decided_at,
    decisions.c.manual_version,
    decisions.c.signed_off_by,
    decisions.c.signed_off_at,
]

SENT_BACK = [
    column
    for column in sent_back_decisions.c
    if column.name not in ("sent_back_id", "claim_id")
]

PAYMENT = [
    payments.c.amount,
    payments.c.paid_at,
    payments.c.signed_off_by,
    payments.c.signed_off_at,
]


def find_claim(db: Connection, claim_id: str) -> dict[str, Any]:
    """Return the claim with its decision, the decisions sent back, oldest first,
    and its payment, or raise a 404."""
    claim = first_row(db, select(claims).where(claims.c.claim_id == claim_id))
    if claim is None:
        raise HTTPException(404, f"Claim {claim_id} not found")
    return {
        **claim,
        "decision": first_row(
            db, select(*DECISION).where(decisions.c.claim_id == claim_id)
        ),
        "sent_back_decisions": all_rows(
            db,
            select(*SENT_BACK)
            .where(sent_back_decisions.c.claim_id == claim_id)
            .order_by(sent_back_decisions.c.sent_back_id),
        ),
        "payment": first_row(
            db, select(*PAYMENT).where(payments.c.claim_id == claim_id)
        ),
    }


@router.get("/claims", operation_id="list_claims", dependencies=[Depends(signed_in)])
def list_claims(db: DB) -> list[dict[str, Any]]:
    """List the claims queue in id order, with each claim's status and decision."""
    return all_rows(db, QUEUE)


@router.get(
    "/claims/{claim_id}",
    operation_id="get_claim",
    dependencies=[Depends(agent_or_handler)],
)
def get_claim(claim_id: str, db: DB) -> dict[str, Any]:
    """Get one claim in full, with its status, decisions and payment."""
    return find_claim(db, claim_id)


def find_policy(db: Connection, policy_id: str) -> dict[str, Any]:
    """Return the policy, or raise a 404."""
    policy = first_row(db, select(policies).where(policies.c.policy_id == policy_id))
    if policy is None:
        raise HTTPException(404, f"Policy {policy_id} not found")
    return policy


@router.get(
    "/policies/{policy_id}",
    operation_id="get_policy",
    dependencies=[Depends(agent_or_handler)],
)
def get_policy(policy_id: str, db: DB) -> dict[str, Any]:
    """Get one policy: the plan, add-ons, purchase date, trip and travelers."""
    return find_policy(db, policy_id)


@router.get(
    "/customers/{customer_id}/claims",
    operation_id="get_claim_history",
    dependencies=[Depends(agent_or_handler)],
)
def get_claim_history(customer_id: str, db: DB) -> dict[str, Any]:
    """Get a customer's earlier claims, without their contact details."""
    history = first_row(
        db,
        select(
            customers.c.customer_id,
            customers.c.name,
            customers.c.customer_since,
            customers.c.previous_claims,
        ).where(customers.c.customer_id == customer_id),
    )
    if history is None:
        raise HTTPException(404, f"Customer {customer_id} not found")
    return history


@router.get(
    "/handlers", operation_id="list_handlers", dependencies=[Depends(signed_in)]
)
def list_handlers(db: DB) -> list[dict[str, Any]]:
    """List the claims handlers and whether each can sign off payouts over the limit."""
    return all_rows(db, select(handlers).order_by(handlers.c.handler_id))


@router.get("/handlers/me", operation_id="get_signed_in_handler")
def get_signed_in_handler(handler: SignedIn) -> dict[str, Any]:
    """Get the signed-in handler and whether they can sign off over the limit."""
    return handler
