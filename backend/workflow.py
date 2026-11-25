"""Write operations: the agent's work on a claim, its failures, decision, payment
and sign-off."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Connection, insert, select, update

from backend.auth import Approver, agent_key, signed_in
from backend.claims import find_claim
from backend.db import DB, all_rows, now, setting
from backend.models import Decision, Failure, Payment, StartClaim, Step
from backend.payouts import find_calculation
from backend.rounds import require_funds
from backend.runs import find_run
from backend.tables import claims, decisions, documents, payments, steps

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


@router.post("/start", operation_id="start_claim", dependencies=[Depends(agent_key)])
def start_claim(claim_id: str, body: StartClaim, db: DB) -> dict[str, Any]:
    """Start the agent's work on a waiting claim, unless its run's round can't spend."""
    with db.begin():
        if body.run_id is not None:
            run = find_run(db, body.run_id)
            if run["round_id"] is not None:
                require_funds(db, run["round_id"])
        require_status(find_claim(db, claim_id), "waiting")
        change_claim(
            db,
            claim_id,
            status="in_progress",
            thread_id=body.thread_id,
            run_id=body.run_id,
        )
    return find_claim(db, claim_id)


@router.post("/failure", operation_id="fail_claim", dependencies=[Depends(agent_key)])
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


@router.post("/steps", operation_id="record_step", dependencies=[Depends(agent_key)])
def record_step(claim_id: str, body: Step, db: DB) -> dict[str, Any]:
    """Record one step of the agent's work on a claim."""
    with db.begin():
        find_claim(db, claim_id)
        return add_step(db, claim_id, body.kind, body.content)


@router.get("/steps", operation_id="list_steps", dependencies=[Depends(signed_in)])
def list_steps(claim_id: str, db: DB) -> list[dict[str, Any]]:
    """List the steps of the agent's work on a claim, in order."""
    find_claim(db, claim_id)
    query = select(steps).where(steps.c.claim_id == claim_id).order_by(steps.c.step_id)
    return all_rows(db, query)


def approved_calculation(
    db: Connection, claim: dict[str, Any], body: Decision
) -> dict[str, Any] | None:
    """The calculation an approval rests on, as claims manual section 14 asks: the
    latest for the claim's current attempt, with the approval's payout. Raise a 422
    when there is none or its payout differs; a decline or a referral has none."""
    if body.decision != "approve":
        return None
    found = find_calculation(db, claim)
    if found is None:
        raise HTTPException(
            422,
            "Claims manual section 14: an approval needs its calculation on file. "
            "Work it out with calculate_payout first",
        )
    if round(found["payout"], 2) != round(body.payout, 2):
        raise HTTPException(
            422,
            "Claims manual section 14: an approval's payout must be its "
            f"calculation's, {money(found['payout'])}. Record that payout, or work "
            "it out again with calculate_payout",
        )
    return {"lines": found["calculation"], "payout": found["payout"]}


def manual_version(db: Connection) -> str:
    """The version of the claims manual in force (claims manual section 13)."""
    query = select(documents.c.version).where(documents.c.document == "claims_manual")
    return db.execute(query).scalar_one()


def decide(db: Connection, claim: dict[str, Any], body: Decision) -> None:
    """Record a decision on a claim in progress, as claims manual section 14 asks,
    with the approval limit in force. An approval stays in progress until it is
    paid, held for a sign-off when its payout is over that limit."""
    require_status(claim, "in_progress")
    claim_id = claim["claim_id"]
    calculation = approved_calculation(db, claim, body)
    limit = setting(db, "payout_approval_limit")
    db.execute(
        insert(decisions).values(
            claim_id=claim_id,
            **body.model_dump(),
            approval_limit=limit,
            calculation=calculation,
            decided_at=now(),
            manual_version=manual_version(db),
        )
    )
    if body.decision != "approve":
        change_claim(db, claim_id, status="decided")
    elif body.payout > limit:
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


@router.post(
    "/decision", operation_id="record_decision", dependencies=[Depends(agent_key)]
)
def record_decision(claim_id: str, body: Decision, db: DB) -> dict[str, Any]:
    """Record the decision on a claim in progress; a repeat of it counts as done."""
    with db.begin():
        claim = find_claim(db, claim_id)
        if claim["decision"] is None:
            decide(db, claim, body)
        else:
            require_same_decision(claim, body)
    return find_claim(db, claim_id)


def needs_sign_off(limit: float) -> HTTPException:
    """The refusal of a payout over the approval limit."""
    return HTTPException(
        403, f"A payout over {money(limit)} needs a handler's sign-off"
    )


def require_payable(claim: dict[str, Any], amount: float) -> None:
    """Raise unless the claim is approved, within the limit in force when it was
    decided, and the amount is its payout."""
    claim_id, decision = claim["claim_id"], claim["decision"]
    if decision is None or decision["decision"] != "approve":
        raise HTTPException(409, f"Claim {claim_id} is not approved")
    if decision["payout"] > decision["approval_limit"]:
        raise needs_sign_off(decision["approval_limit"])
    if round(amount, 2) != round(decision["payout"], 2):
        raise HTTPException(
            422,
            f"The amount must be the approved payout of {money(decision['payout'])}",
        )


def record_payment(db: Connection, claim: dict[str, Any]) -> None:
    """Pay a claim its approved payout, with the decision's sign-off if it has one,
    and decide the claim."""
    decision = claim["decision"]
    db.execute(
        insert(payments).values(
            claim_id=claim["claim_id"],
            amount=decision["payout"],
            paid_at=now(),
            signed_off_by=decision["signed_off_by"],
            signed_off_at=decision["signed_off_at"],
        )
    )
    change_claim(db, claim["claim_id"], status="decided")


@router.post("/payment", operation_id="pay_claim", dependencies=[Depends(agent_key)])
def pay_claim(claim_id: str, body: Payment, db: DB) -> dict[str, Any]:
    """Pay the approved payout on a claim, within the approval limit."""
    with db.begin():
        limit = setting(db, "payout_approval_limit")
        if body.amount > limit:
            raise needs_sign_off(limit)
        claim = find_claim(db, claim_id)
        if claim["payment"] is None:
            require_payable(claim, body.amount)
            record_payment(db, claim)
        elif round(claim["payment"]["amount"], 2) != round(body.amount, 2):
            raise HTTPException(409, f"Claim {claim_id} is already paid")
    return find_claim(db, claim_id)


@router.post(
    "/hold", operation_id="hold_for_sign_off", dependencies=[Depends(agent_key)]
)
def hold_for_sign_off(claim_id: str, db: DB) -> dict[str, Any]:
    """Hold an approved, unpaid claim in progress for a handler's sign-off."""
    with db.begin():
        claim = find_claim(db, claim_id)
        require_status(claim, "in_progress")
        decision = claim["decision"]
        if decision is None or decision["decision"] != "approve":
            raise HTTPException(409, f"Claim {claim_id} is not approved")
        change_claim(db, claim_id, status="waiting_for_sign_off")
    return find_claim(db, claim_id)


@router.post("/sign-off", operation_id="sign_off_claim")
def sign_off_claim(claim_id: str, handler: Approver, db: DB) -> dict[str, Any]:
    """Sign off a held payout as the signed-in handler, which pays it."""
    with db.begin():
        claim = find_claim(db, claim_id)
        if claim["copy_of"]:
            raise HTTPException(
                409,
                f"Claim {claim_id} is a copy for an evaluation, which nobody signs off",
            )
        require_status(claim, "waiting_for_sign_off")
        db.execute(
            update(decisions)
            .where(decisions.c.claim_id == claim_id)
            .values(signed_off_by=handler["name"], signed_off_at=now())
        )
        record_payment(db, find_claim(db, claim_id))
    return find_claim(db, claim_id)
