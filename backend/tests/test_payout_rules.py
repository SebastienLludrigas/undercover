import json

import pytest

from backend.db import ROOT
from backend.models import Line, PayoutRequest
from backend.payout_rules import work_out_payout

PLANS = json.loads((ROOT / "data" / "plans.json").read_text(encoding="utf-8"))


def policy(plan="premium", add_ons=(), travelers=1, trip_cost=4000.0):
    return {
        "plan": plan,
        "add_ons": list(add_ons),
        "travelers": [f"Traveler {n}" for n in range(travelers)],
        "trip": {"trip_cost": trip_cost},
    }


def line(amount, kind="item", **fields):
    defaults = {"description": "Line", "quantity": 1, "nights": 0, "hours": 0.0}
    return Line.model_validate({**defaults, **fields, "amount": amount, "kind": kind})


def payout(
    lines, benefit="trip_cancellation", paid_by_others=0.0, on=None, limit=1000.0
):
    request = PayoutRequest.model_validate(
        {"benefit": benefit, "lines": lines, "paid_by_others": paid_by_others}
    )
    return work_out_payout(on or policy(), PLANS, limit, request)


def test_an_item_over_the_per_item_limit_is_limited():
    result = payout([line(420.0, description="Wool suit")])
    assert result["calculation"] == [
        {"step": "Wool suit, limited to $300.00", "amount": 300.0}
    ]
    assert result["payout"] == 300.0


def test_the_per_item_limit_counts_each_item():
    assert payout([line(1000.0, quantity=4)])["payout"] == 1000.0
    assert payout([line(1300.0, quantity=4)])["payout"] == 1200.0


@pytest.mark.parametrize(
    ("add_ons", "expected"), [((), 300.0), (("electronics_plus",), 1099.0)]
)
def test_electronics_plus_raises_the_limit(add_ons, expected):
    phone = [line(1099.0, kind="electronics")]
    assert payout(phone, on=policy(add_ons=add_ons))["payout"] == expected


def test_cash_is_paid_up_to_100_in_all():
    result = payout([line(80.0, kind="cash"), line(60.0, kind="cash")])
    assert result["calculation"] == [
        {"step": "Cash, up to $100 in all", "amount": 100.0}
    ]


def test_a_hotel_is_limited_per_room_per_night():
    three = policy(travelers=3)
    assert payout([line(2000.0, kind="hotel", nights=2)], on=three)["payout"] == 1400.0


def test_meals_without_receipts_are_paid_per_traveler_per_day():
    two = policy(travelers=2)
    meals = [line(500.0, kind="meals_without_receipts", hours=30)]
    assert payout(meals, on=two)["payout"] == 140.0


def test_what_others_paid_comes_off():
    result = payout([line(245.0, kind="expense")], paid_by_others=45.0)
    assert result["calculation"][-1] == {
        "step": "Less what others have paid or refunded",
        "amount": -45.0,
    }
    assert result["payout"] == 200.0


@pytest.mark.parametrize(
    ("benefit", "expected"),
    [("baggage", 150.0), ("emergency_medical", 150.0), ("trip_delay", 200.0)],
)
def test_the_deductible_applies_to_baggage_and_medical_only(benefit, expected):
    assert payout([line(200.0, kind="expense")], benefit=benefit)["payout"] == expected


def test_the_benefit_maximum_caps_the_payout():
    result = payout([line(900.0, kind="expense")], benefit="trip_delay")
    assert result["calculation"][-1] == {
        "step": "Less the amount over the maximum of $800",
        "amount": -100.0,
    }
    assert result["payout"] == 800.0


@pytest.mark.parametrize("benefit", ["trip_cancellation", "trip_interruption"])
def test_cancellation_is_capped_at_the_trip_cost(benefit):
    cheap = policy(trip_cost=1200.0)
    assert payout([line(3000.0, kind="expense")], benefit, on=cheap)["payout"] == 1200.0


def test_nothing_is_left_to_pay():
    result = payout([line(80.0, kind="expense")], paid_by_others=120.0)
    assert result["calculation"][-1] == {
        "step": "Nothing is left to pay",
        "amount": 40.0,
    }
    assert result["payout"] == 0.0


def test_needs_sign_off_follows_the_approval_limit():
    lines = [line(550.0, kind="expense")]
    assert not payout(lines)["needs_sign_off"]
    assert payout(lines, limit=500.0)["needs_sign_off"]
