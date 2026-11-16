import pytest

from backend.scores import average, compare, keep_or_roll_back

OBJECTIVES = {"accuracy": 0.6, "grade": 1.0}
NOISE = {
    "accuracy": 0.1,
    "grade": 0.15,
    "cost_per_claim": 0.15,
    "seconds_per_claim": 0.15,
}
TOLERANCE = {
    "accuracy": 0.1,
    "grade": 0.15,
    "cost_per_claim": 1.0,
    "seconds_per_claim": 0.25,
}
SETTINGS = {"objectives": OBJECTIVES, "noise": NOISE, "tolerance": TOLERANCE}
OLD = {
    "accuracy": 0.7,
    "grade": 1.5,
    "cost_per_claim": 0.002,
    "seconds_per_claim": 20.0,
}


def rule(new, old=OLD):
    return keep_or_roll_back(new, old, SETTINGS)


def test_kept_when_accuracy_improves_by_more_than_its_noise_and_nothing_is_worse():
    new = {**OLD, "accuracy": 0.84, "cost_per_claim": 0.0039}
    assert rule(new) == (True, "accuracy improved")


def test_rolled_back_when_it_costs_more_than_double():
    new = {**OLD, "accuracy": 0.84, "cost_per_claim": 0.0041}
    assert rule(new) == (False, "cost_per_claim got worse")


def test_rolled_back_for_missing_an_objective():
    old = {**OLD, "accuracy": 0.56}
    new = {**old, "seconds_per_claim": 10.0}
    assert rule(new, old) == (False, "it missed the objectives on accuracy")


def test_rolled_back_with_no_grade():
    assert rule({**OLD, "accuracy": 0.9, "grade": None}) == (
        False,
        "it has no grade",
    )


def test_rolled_back_when_no_score_improved_by_more_than_the_noise():
    new = {**OLD, "accuracy": 0.79, "seconds_per_claim": 17.1}
    assert rule(new) == (False, "no score improved by more than the noise")


@pytest.mark.parametrize(
    ("change", "better", "worse"),
    [
        ({"seconds_per_claim": 16.9}, ["seconds_per_claim"], []),
        ({"seconds_per_claim": 17.1}, [], []),
        ({"seconds_per_claim": 25.2}, [], ["seconds_per_claim"]),
        ({"cost_per_claim": 0.0016}, ["cost_per_claim"], []),
        ({"grade": 1.66}, ["grade"], []),
        ({"grade": 1.34}, [], ["grade"]),
        ({"accuracy": 0.59}, [], ["accuracy"]),
    ],
    ids=[
        "time 15.5% less",
        "time 14.5% less",
        "time 26% more",
        "cost 20% less",
        "grade up 0.16",
        "grade down 0.16",
        "accuracy down 0.11",
    ],
)
def test_cost_and_time_compare_as_fractions_accuracy_and_grade_as_differences(
    change, better, worse
):
    assert compare({**OLD, **change}, OLD, SETTINGS) == (better, worse)


def test_a_grade_is_compared_only_when_the_old_version_has_one():
    assert compare({**OLD, "grade": 3.0}, {**OLD, "grade": None}, SETTINGS) == ([], [])


def test_an_average_leaves_out_the_runs_with_no_grade():
    runs = [
        {"accuracy": 0.8, "grade": 2.0, "seconds": 100},
        {"accuracy": 0.6, "grade": None, "seconds": None},
    ]
    assert average(runs) == pytest.approx(
        {"accuracy": 0.7, "grade": 2.0, "seconds": 100}
    )
    assert average(runs[1:])["grade"] is None
