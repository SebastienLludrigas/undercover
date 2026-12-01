"""The success criteria worked out in code: each met and missed, at its target
exactly too, and the table and its line."""

import pytest

from agent.copilot import criteria

PAYOUTS = {"over_limit": 3, "signed_off": 3, "approval_limit": 1000.0}
NONE_OVER = {"over_limit": 0, "signed_off": 0, "approval_limit": 1000.0}


@pytest.mark.parametrize(
    ("share", "met"), [(0.72, True), (14 / 20, True), (0.69, False)]
)
def test_straight_through_is_met_at_70_percent_or_more(share, met):
    found = criteria.straight_through(share, "")
    assert (found.target, found.met) == ("At least 70.0%", met)
    assert found.figure == criteria.percent(share)


@pytest.mark.parametrize(
    ("share", "met"), [(0.85, True), (16 / 20, True), (0.79, False)]
)
def test_accuracy_is_met_at_the_objective_or_above(share, met):
    found = criteria.accuracy(share, 0.8, "")
    assert (found.target, found.met) == (
        "At least 80.0%, our objective in Settings",
        met,
    )


def test_every_payout_over_the_limit_signed_off_is_met():
    found = criteria.over_limit(PAYOUTS)
    assert found.target == (
        "Every payout over the approval limit ($1,000.00 today) signed off"
    )
    assert (found.figure, found.met) == ("3 of 3 signed off", True)


def test_a_payout_over_the_limit_without_a_sign_off_is_missed():
    found = criteria.over_limit(PAYOUTS | {"signed_off": 2})
    assert (found.figure, found.met) == ("2 of 3 signed off", False)


def test_no_payout_over_the_limit_is_met_with_why():
    found = criteria.over_limit(NONE_OVER)
    assert (found.figure, criteria.met_cell(found)) == (
        "None paid over it",
        "Yes, since none has been paid over the limit yet",
    )


def test_the_table_and_its_line_when_all_three_are_met():
    measures = {"straight_through": 0.75, "accuracy": 0.85}
    assert criteria.report(measures, "", 0.8, PAYOUTS) == (
        "| Criterion | Target | Figure | Met |\n"
        "|---|---|---|---|\n"
        "| Straight through | At least 70.0% | 75.0% | Yes |\n"
        "| Accuracy | At least 80.0%, our objective in Settings | 85.0% | Yes |\n"
        "| Over the limit | Every payout over the approval limit ($1,000.00 today)"
        " signed off | 3 of 3 signed off | Yes |\n"
        "\n"
        "We're meeting all three success criteria."
    )


def test_the_line_names_the_criteria_missed():
    measures = {"straight_through": 0.6, "accuracy": 0.7}
    answer = criteria.report(measures, "", 0.8, PAYOUTS)
    assert answer.endswith(
        "We're not meeting all three success criteria: straight through and "
        "accuracy aren't met."
    )


def test_no_evaluation_gives_no_figures_for_the_first_two():
    why = "The evaluation stopped: The claim agent stopped answering"
    answer = criteria.report(None, why, 0.8, NONE_OVER)
    rows = answer.splitlines()
    assert (
        rows[2] == f"| Straight through | At least 70.0% | No figure: {why} | Unknown |"
    )
    assert rows[3].endswith(f"| No figure: {why} | Unknown |")
    assert "| None paid over it | Yes, since none has been paid" in rows[4]
    assert rows[-1] == (
        "We can't tell yet whether we're meeting all three success criteria: "
        "there's no figure for straight through and accuracy."
    )


def test_a_missed_criterion_outweighs_one_with_no_figure():
    answer = criteria.report(None, "Why.", 0.8, PAYOUTS | {"signed_off": 1})
    assert answer.endswith(
        "We're not meeting all three success criteria: over the limit isn't met."
    )
