from types import SimpleNamespace

from openrouter.utils import RetryConfig

from backend import judge
from backend.tests.conftest import B, jev

ASK = judge.ask
"""Jev's one call itself, which every test otherwise finds stubbed."""

STATE = {
    "handler": {"decision": "approve", "reason": "Covered.", "reference": "3"},
    "agent": {"decision": "approve", "reason": "Covered under 3.", "section": "3"},
}


def test_the_letter_is_the_most_likely_level_not_the_score_rounded(monkeypatch):
    answer = jev(1.4, {"0": 0.3, "1": 0.1, "2": 0.45, "3": 0.15}, 0.7, 0.4, 0.0002)
    monkeypatch.setattr(judge, "ask", lambda _: answer)
    assert judge.grade(STATE) == {
        "grade": 1.4,
        "letter": "B",
        "same_grounds": 0.7,
        "same_section": 0.4,
        "cost": 0.0002,
    }


def test_the_judge_asks_jev_once_with_no_retries_and_a_10_second_timeout(
    monkeypatch,
):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return B

    decisions = SimpleNamespace(create=create)
    client = SimpleNamespace(alpha=SimpleNamespace(decisions=decisions))
    monkeypatch.setattr(judge, "client", lambda: client)
    monkeypatch.setattr(judge, "origin", lambda: "http://judge.test")
    assert ASK(STATE) is B
    [call] = calls
    assert call["model"] == "typesafe/jev-1.13"
    assert call["state"] == STATE
    assert set(call["questions"]) == {"grade", "same_grounds", "same_section"}
    assert call["server_url"] == "http://judge.test"
    assert call["timeout_ms"] == 10_000
    assert isinstance(call["retries"], RetryConfig)
    assert call["retries"].strategy == "none"
    assert call["retries"].retry_connection_errors is False


def test_the_rubric_is_the_labs_four_grades_in_order():
    assert judge.GRADES == ["F", "C", "B", "A"]
    criteria = judge.QUESTIONS["grade"]["criteria"]
    assert [c.split(":")[0] for c in criteria] == judge.GRADES
