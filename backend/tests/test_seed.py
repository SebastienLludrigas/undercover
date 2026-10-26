from fastapi.testclient import TestClient

from backend import seed
from backend.db import connect, setting
from backend.main import app


def test_seed_counts(tmp_path):
    counts = seed.seed(tmp_path / "undercover.db")
    assert counts == {"handlers": 3, "customers": 49, "policies": 50, "claims": 25}


def test_seed_replaces_an_existing_database(tmp_path):
    path = tmp_path / "undercover.db"
    seed.seed(path)
    seed.seed(path)
    db = connect(path)
    assert db.execute("SELECT count(*) FROM claims").fetchone()[0] == 25
    db.close()


def test_seed_settings(tmp_path):
    path = tmp_path / "undercover.db"
    seed.seed(path)
    db = connect(path)
    assert setting(db, "payout_approval_limit") == 1000.0
    assert setting(db, "policy_wording").startswith("# UnderCover Travel Insurance")
    assert setting(db, "claims_manual").startswith("# UnderCover Claims Handling")
    db.close()


def test_main_prints_counts(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "undercover.db"))
    seed.main()
    assert capsys.readouterr().out == (
        "Seeded 25 claims, 50 policies, 49 customers and 3 handlers "
        "into undercover.db\n"
    )


def test_startup_seeds_a_missing_database(tmp_path, monkeypatch):
    path = tmp_path / "undercover.db"
    monkeypatch.setenv("UNDERCOVER_DB", str(path))
    with TestClient(app) as client:
        assert len(client.get("/api/claims").json()) == 25
    assert path.exists()
