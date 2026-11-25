"""UnderCover's payout rules for an approved claim.

The rules come from section 10 of the policy wording, the plan limits in
context/plans.yaml and sections 6, 7 and 10 of the claims manual. The plans and the
approval limit are passed in from the company settings.
"""

from math import ceil, inf
from typing import Any, TypedDict

from backend.models import Benefit, Line, PayoutRequest

CASH_LIMIT = 100.0
HOTEL_NIGHT_LIMIT = 350.0
MEALS_PER_TRAVELER_PER_DAY = 35.0

BENEFIT_MAXIMUM = {
    "trip_cancellation": "trip_cancellation_max",
    "trip_interruption": "trip_cancellation_max",
    "trip_delay": "trip_delay_max",
    "baggage_delay": "baggage_delay_max",
    "baggage": "baggage_max",
    "passport": "passport_max",
    "emergency_medical": "emergency_medical_max",
}


class CalculationStep(TypedDict):
    """One line of the calculation."""

    step: str
    amount: float


class Payout(TypedDict):
    """The payout on a claim and the calculation behind it."""

    calculation: list[CalculationStep]
    payout: float
    needs_sign_off: bool


def step(description: str, amount: float) -> CalculationStep:
    """Make one line of the calculation, rounded to the cent."""
    return {"step": description, "amount": round(amount, 2)}


def plan_for(policy: dict[str, Any], plans: dict[str, Any]) -> dict[str, Any]:
    """Return the plan a policy is on."""
    return next(plan for plan in plans["plans"] if plan["plan"] == policy["plan"])


def electronics_limit(policy: dict[str, Any], plans: dict[str, Any]) -> float:
    """Return the per-item limit for electronics, raised by Electronics Plus."""
    if "electronics_plus" not in policy["add_ons"]:
        return plan_for(policy, plans)["per_item_limit"]
    add_on = next(a for a in plans["add_ons"] if a["add_on"] == "electronics_plus")
    return add_on["electronics_per_item_limit"]


def limit_for(line: Line, policy: dict[str, Any], plans: dict[str, Any]) -> float:
    """Return the most UnderCover pays for one line of a claim, or infinity when the
    line has no limit of its own."""
    travelers = len(policy["travelers"])
    match line.kind:
        case "item":
            return plan_for(policy, plans)["per_item_limit"] * line.quantity
        case "electronics":
            return electronics_limit(policy, plans) * line.quantity
        case "hotel":
            return HOTEL_NIGHT_LIMIT * ceil(travelers / 2) * line.nights
        case "meals_without_receipts":
            return MEALS_PER_TRAVELER_PER_DAY * travelers * ceil(line.hours / 24)
        case _:
            return inf


def eligible_amount(
    line: Line, policy: dict[str, Any], plans: dict[str, Any]
) -> CalculationStep:
    """Return the step for one line: the amount claimed, or its limit if lower."""
    limit = limit_for(line, policy, plans)
    if line.amount > limit:
        return step(f"{line.description}, limited to ${limit:,.2f}", limit)
    return step(line.description, line.amount)


def covered_lines(
    lines: list[Line], policy: dict[str, Any], plans: dict[str, Any]
) -> list[CalculationStep]:
    """Return the eligible amount of each line, with cash taken together up to its
    limit."""
    calculation = [
        eligible_amount(line, policy, plans) for line in lines if line.kind != "cash"
    ]
    cash = sum(line.amount for line in lines if line.kind == "cash")
    if cash:
        calculation.append(
            step(f"Cash, up to ${CASH_LIMIT:,.0f} in all", min(cash, CASH_LIMIT))
        )
    return calculation


def benefit_maximum(
    policy: dict[str, Any], plan: dict[str, Any], benefit: Benefit
) -> float:
    """Return the most the plan pays for a benefit, capped at the trip cost for Trip
    Cancellation and Interruption."""
    maximum = plan[BENEFIT_MAXIMUM[benefit]]
    if benefit in ("trip_cancellation", "trip_interruption"):
        return min(maximum, policy["trip"]["trip_cost"])
    return maximum


def work_out_payout(
    policy: dict[str, Any],
    plans: dict[str, Any],
    approval_limit: float,
    request: PayoutRequest,
) -> Payout:
    """Work out the payout on an approved claim, following section 10 of the policy
    wording, and whether it needs a handler's sign-off."""
    calculation = covered_lines(request.lines, policy, plans)
    total = sum(entry["amount"] for entry in calculation)
    plan = plan_for(policy, plans)

    if request.paid_by_others:
        paid = request.paid_by_others
        calculation.append(step("Less what others have paid or refunded", -paid))
        total -= paid

    deductible = min(plan["deductible"], max(total, 0))
    if request.benefit in plans["deductible_applies_to"] and deductible:
        calculation.append(step("Less the deductible", -deductible))
        total -= deductible

    maximum = benefit_maximum(policy, plan, request.benefit)
    if total > maximum:
        calculation.append(
            step(
                f"Less the amount over the maximum of ${maximum:,.0f}", maximum - total
            )
        )
        total = maximum

    if total < 0:
        calculation.append(step("Nothing is left to pay", -total))
        total = 0.0

    payout = round(total, 2)
    return {
        "calculation": calculation,
        "payout": payout,
        "needs_sign_off": payout > approval_limit,
    }
