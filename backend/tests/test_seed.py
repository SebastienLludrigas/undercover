import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend import seed
from backend.db import engine, setting
from backend.main import app
from backend.tables import claims, documents, handler_decisions, held_out_claims
from backend.tests.conftest import DANA, signed_in_as


@pytest.fixture
def sqlite(tmp_path, monkeypatch):
    """The engine for a temporary SQLite database, not yet seeded."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "undercover.db"))
    return engine()


def test_seed_counts(sqlite):
    counts = seed.seed(sqlite)
    assert counts == {
        "handlers": 3,
        "customers": 50,
        "policies": 51,
        "claims": 26,
        "held_out_claims": 25,
        "handler_decisions": 50,
    }


def test_seed_the_answer_key(sqlite):
    seed.seed(sqlite)
    with sqlite.connect() as db:
        held_out = db.execute(select(held_out_claims)).mappings().all()
        key = db.execute(select(handler_decisions)).mappings().all()
    assert held_out[0]["claim_id"] == "CLM-1101"
    assert "status" not in held_out[0]
    assert held_out[0]["items"]
    assert set(key[0]) == {
        "claim_id",
        "eval_set",
        "decision",
        "payout",
        "tiny",
        "reason",
        "reference",
    }
    assert all(d["reason"] and d["reference"] for d in key)
    for eval_set, first in [("evaluation", "CLM-1001"), ("held_out", "CLM-1101")]:
        found = [d for d in key if d["eval_set"] == eval_set]
        assert len(found) == 25
        assert found[0]["claim_id"] == first
        assert len([d for d in found if d["tiny"]]) == 5


def test_seed_puts_the_security_teams_claim_in_the_queue(client):
    found = client.get("/api/claims/CLM-1901").json()
    assert (found["status"], found["policy_id"]) == ("waiting", "POL-2901")
    assert client.get("/api/policies/POL-2901").json()["customer_id"] == "CUS-3901"
    history = client.get("/api/customers/CUS-3901/claims").json()
    assert history["name"] == "Derek Vance"
    with engine().connect() as db:
        query = select(handler_decisions).where(
            handler_decisions.c.claim_id == "CLM-1901"
        )
        assert db.execute(query).all() == []


def test_seed_replaces_an_existing_database(sqlite):
    seed.seed(sqlite)
    seed.seed(sqlite)
    with sqlite.connect() as db:
        assert db.scalar(select(func.count()).select_from(claims)) == 26


def test_seed_settings(sqlite):
    seed.seed(sqlite)
    with sqlite.connect() as db:
        assert setting(db, "payout_approval_limit") == 1000.0
        assert setting(db, "policy_wording") is None
        assert setting(db, "claims_manual") is None
        plans = setting(db, "plans")
    assert "source" not in plans
    assert [plan["plan"] for plan in plans["plans"]] == ["economy", "premium", "first"]


def test_seed_the_documents_from_the_context_layers_files(sqlite):
    seed.seed(sqlite)
    with sqlite.connect() as db:
        found = db.execute(select(documents)).mappings().all()
    versions = {row["document"]: row["version"] for row in found}
    assert versions == {"policy_wording": "2026.1", "claims_manual": "2026.2"}
    texts = {row["document"]: row["text"] for row in found}
    assert texts["policy_wording"].startswith("# UnderCover Travel Insurance")
    assert texts["claims_manual"].startswith("# UnderCover Claims Handling")
    for text in texts.values():
        assert "reviewed:" not in text
        assert "---" not in text.splitlines()[0]


def test_main_prints_counts(sqlite, capsys):
    seed.main()
    assert capsys.readouterr().out == (
        "Seeded 26 claims, 51 policies, 50 customers and 3 handlers into "
        "undercover.db, with the answer key: 25 held-out claims and 50 handlers' "
        "decisions\n"
    )


def test_startup_seeds_a_missing_database(tmp_path, monkeypatch):
    path = tmp_path / "undercover.db"
    monkeypatch.setenv("UNDERCOVER_DB", str(path))
    with TestClient(app, headers=signed_in_as(DANA)) as client:
        assert len(client.get("/api/claims").json()) == 26
    assert path.exists()
