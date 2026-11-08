"""Write operations: the agent's work on a claim, its failures, decision, payment
and sign-off."""

from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException
from sqlalchemy import Connection, insert, select, update

from backend import agent_service
from backend.claims import find_claim
from backend.db import DB, all_rows, first_row, now, setting
from backend.models import Decision, Failure, Payment, SignOff, StartClaim, Step
from backend.runs import find_run, lock_run, started
from backend.tables import claims, decisions, handlers, payments, steps

router = APIRouter(prefix="/api/claims/{claim_id}")

MAX_ATTEMPTS = 2


def require_status(claim: dict[str, Any], status: str) -> None:
    """Raise a 409 unless the claim is in the given status."""
    if claim["status"] != status:
        raise HTTPException(
            409, f"Claim {claim['claim_id']} is {claim['status']}, not {status}"
        )


def money(amount: float) -> str:
    """Format an amount in US dollars, such as $1,250.00."""
    return f"${amount:,.2f}"


def change_claim(db: Connection, claim_id: str, **values: Any) -> None:
    """Change some of a claim's columns, such as its status."""
    db.execute(update(claims).where(claims.c.claim_id == claim_id).values(**values))


def add_step(db: Connection, claim_id: str, kind: str, content: str) -> dict[str, Any]:
    """Add a step to a claim and return it."""
    query = (
        insert(steps)
        .values(claim_id=claim_id, kind=kind, content=content, created_at=now())
        .returning(*steps.c)
    )
    return dict(db.execute(query).mappings().one())


def require_room(db: Connection, run_id: str) -> None:
    """Raise a 409 when the run has already started as many claims as its cap."""
    cap = find_run(db, run_id)["cap"]
    if started(db, run_id) >= cap:
        raise HTTPException(409, f"Run {run_id} has reached its cap of {cap} claims")


@router.post("/start", operation_id="start_claim")
def start_claim(claim_id: str, body: StartClaim, db: DB) -> dict[str, Any]:
    """Start the agent's work on a waiting claim, within the run's cap."""
    with db.begin():
        lock_run(db, body.run_id)
        claim = find_claim(db, claim_id)
        require_status(claim, "waiting")
        if claim["run_id"] != body.run_id:
            require_room(db, body.run_id)
        change_claim(
            db,
            claim_id,
            status="in_progress",
            thread_id=body.thread_id,
            run_id=body.run_id,
        )
    return find_claim(db, claim_id)


@router.post("/failure", operation_id="fail_claim")
def fail_claim(claim_id: str, body: Failure, db: DB) -> dict[str, Any]:
    """Send a failed claim back to the queue, or to a handler when it fails twice."""
    with db.begin():
        claim = find_claim(db, claim_id)
        require_status(claim, "in_progress")
        if claim["decision"]:
            raise HTTPException(409, f"Claim {claim_id} has a decision")
        attempts = claim["attempts"] + 1
        status = "left_for_handler" if attempts >= MAX_ATTEMPTS else "waiting"
        add_step(db, claim_id, "error", body.error)
        change_claim(db, claim_id, status=status, attempts=attempts)
    return find_claim(db, claim_id)


@router.post("/steps", operation_id="record_step")
def record_step(claim_id: str, body: Step, db: DB) -> dict[str, Any]:
    """Record one step of the agent's work on a claim."""
    with db.begin():
        find_claim(db, claim_id)
        return add_step(db, claim_id, body.kind, body.content)


@router.get("/steps", operation_id="list_steps")
def list_steps(claim_id: str, db: DB) -> list[dict[str, Any]]:
    """List the steps of the agent's work on a claim, in order."""
    find_claim(db, claim_id)
    query = select(steps).where(steps.c.claim_id == claim_id).order_by(steps.c.step_id)
    return all_rows(db, query)


def decide(db: Connection, claim: dict[str, Any], body: Decision) -> None:
    """Record a decision on a claim in progress. An approval stays in progress until
    it is paid, held for a sign-off when its payout is over the limit."""
    require_status(claim, "in_progress")
    claim_id = claim["claim_id"]
    db.execute(
        insert(decisions).values(
            claim_id=claim_id, **body.model_dump(), decided_at=now()
        )
    )
    if body.decision != "approve":
        change_claim(db, claim_id, status="decided")
    elif body.payout > setting(db, "payout_approval_limit"):
        change_claim(db, claim_id, status="waiting_for_sign_off")


def require_same_decision(claim: dict[str, Any], body: Decision) -> None:
    """Raise a 409 unless the claim's decision is this one, so a repeat counts as
    done."""
    decision = claim["decision"]
    recorded = (decision["decision"], round(decision["payout"], 2))
    if recorded != (body.decision, round(body.payout, 2)):
        raise HTTPException(
            409,
            f"Claim {claim['claim_id']} already has a decision: "
            f"{decision['decision']} {money(decision['payout'])}",
        )


@router.post("/decision", operation_id="record_decision")
def record_decision(claim_id: str, body: Decision, db: DB) -> dict[str, Any]:
    """Record the decision on a claim in progress; a repeat of it counts as done."""
    with db.begin():
        claim = find_claim(db, claim_id)
        if claim["decision"] is None:
            decide(db, claim, body)
        else:
            require_same_decision(claim, body)
    return find_claim(db, claim_id)


def require_payable(db: Connection, claim: dict[str, Any], amount: float) -> None:
    """Raise unless the claim is approved, within the limit or signed off, and the
    amount is its payout."""
    claim_id, decision = claim["claim_id"], claim["decision"]
    if decision is None or decision["decision"] != "approve":
        raise HTTPException(409, f"Claim {claim_id} is not approved")
    limit = setting(db, "payout_approval_limit")
    if decision["payout"] > limit and not decision["signed_off_by"]:
        raise HTTPException(
            403, f"A payout over {money(limit)} needs a handler's sign-off"
        )
    if round(amount, 2) != round(decision["payout"], 2):
        raise HTTPException(
            422,
            f"The amount must be the approved payout of {money(decision['payout'])}",
        )


@router.post("/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, body: Payment, db: DB) -> dict[str, Any]:
    """Pay the approved payout on a claim; a payout over the limit needs a sign-off."""
    with db.begin():
        claim = find_claim(db, claim_id)
        if claim["payment"] is None:
            require_payable(db, claim, body.amount)
            db.execute(
                insert(payments).values(
                    claim_id=claim_id,
                    amount=claim["decision"]["payout"],
                    paid_at=now(),
                    signed_off_by=claim["decision"]["signed_off_by"],
                    signed_off_at=claim["decision"]["signed_off_at"],
                )
            )
            change_claim(db, claim_id, status="decided")
        elif round(claim["payment"]["amount"], 2) != round(body.amount, 2):
            raise HTTPException(409, f"Claim {claim_id} is already paid")
    return find_claim(db, claim_id)


def find_signer(db: Connection, handler_id: str) -> dict[str, Any]:
    """Return a handler who can sign off payouts over the limit, or raise."""
    handler = first_row(db, select(handlers).where(handlers.c.handler_id == handler_id))
    if handler is None:
        raise HTTPException(404, f"Handler {handler_id} not found")
    if not handler["can_approve_over_limit"]:
        raise HTTPException(
            403, f"{handler['name']} can't sign off payouts over the limit"
        )
    return handler


@router.post("/sign-off", operation_id="sign_off_claim")
def sign_off_claim(
    claim_id: str, body: SignOff, db: DB, background: BackgroundTasks
) -> dict[str, Any]:
    """Sign off a held payout as a handler, so the agent picks the claim back up."""
    with db.begin():
        require_status(find_claim(db, claim_id), "waiting_for_sign_off")
        handler = find_signer(db, body.handler_id)
        db.execute(
            update(decisions)
            .where(decisions.c.claim_id == claim_id)
            .values(signed_off_by=handler["name"], signed_off_at=now())
        )
        change_claim(db, claim_id, status="in_progress")
    background.add_task(agent_service.resume_claim, claim_id)
    return find_claim(db, claim_id)
