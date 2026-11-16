import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.tests.conftest import MARCUS, signed_in_as

VALUES = {
    "payout_approval_limit": 1000.0,
    "objectives": {"accuracy": 0.6, "grade": 1.0},
    "noise": {
        "accuracy": 0.1,
        "grade": 0.15,
        "cost_per_claim": 0.15,
        "seconds_per_claim": 0.15,
    },
    "tolerance": {
        "accuracy": 0.1,
        "grade": 0.15,
        "cost_per_claim": 1.0,
        "seconds_per_claim": 0.25,
    },
    "round_spending_limit": 0.5,
    "round_claim_agents": 25,
}


def test_the_settings_start_with_the_labs_values(client, monkeypatch):
    monkeypatch.delenv("MODEL_NAME", raising=False)
    found = client.get("/api/settings").json()
    assert found["values"] == VALUES
    assert found["changes"] == []
    luna = found["models_allowed"]["openai/gpt-6-luna"]
    assert luna == {
        "reasoning_efforts": ["none", "low", "medium"],
        "price_per_million_tokens": {"input": 0.1, "output": 0.5},
    }
    assert len(found["models_allowed"]) == 3


def test_a_change_records_each_setting_changed(client):
    changed = VALUES | {
        "payout_approval_limit": 1500.0,
        "noise": VALUES["noise"] | {"grade": 0.2},
    }
    found = client.put("/api/settings", json=changed).json()
    assert found["values"] == changed
    assert [(c["key"], c["value"], c["changed_by"]) for c in found["changes"]] == [
        ("noise", changed["noise"], "Dana Whitfield"),
        ("payout_approval_limit", 1500.0, "Dana Whitfield"),
    ]
    assert all(c["changed_at"] for c in found["changes"])


def test_a_handler_who_cant_approve_over_the_limit_cant_change_them(client):
    response = client.put(
        "/api/settings",
        json=VALUES | {"round_claim_agents": 5},
        headers=signed_in_as(MARCUS),
    )
    assert response.status_code == 403
    assert client.get("/api/settings").json()["values"] == VALUES


def test_a_change_needs_a_sign_in(client):
    response = TestClient(app).put("/api/settings", json=VALUES)
    assert response.status_code == 401


@pytest.mark.parametrize(
    "change",
    [
        {"payout_approval_limit": 0},
        {"round_claim_agents": 26},
        {"round_spending_limit": -1},
        {"objectives": {"accuracy": 1.5, "grade": 1.0}},
        {"noise": VALUES["noise"] | {"grade": -0.1}},
    ],
)
def test_settings_out_of_range_are_refused(client, change):
    assert client.put("/api/settings", json=VALUES | change).status_code == 422


def test_with_model_name_only_that_model_is_allowed(client, monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert client.get("/api/settings").json()["models_allowed"] == {
        "openrouter/free": {
            "reasoning_efforts": ["default"],
            "price_per_million_tokens": {"input": 0, "output": 0},
        }
    }
