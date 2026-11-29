from sqlalchemy import insert

from backend.db import ROOT, engine
from backend.tables import configuration_versions
from backend.tests.test_rounds import ROUND, open_round

INSTRUCTIONS = (ROOT / "backend" / "instructions" / "claim.md").read_text()


def add_version(version, status="kept", **values):
    """Add a version of the configuration, as an approved round would."""
    row = {
        "version": version,
        "instructions": f"Version {version}.",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "medium",
        "reason": "A test.",
        "proposed_by": "The improver",
        "approved_by": "Dana Whitfield",
        "approved_at": "2026-11-16T10:00:00+00:00",
        "based_on": 1,
        "round_id": None,
        "status": status,
        "why": None,
    }
    with engine().begin() as db:
        db.execute(insert(configuration_versions).values(row | values))


def test_version_1_is_the_current_version(client):
    current = client.get("/api/versions/current").json()
    assert current == {
        "version": 1,
        "instructions": INSTRUCTIONS,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
    }
    assert client.get("/api/versions/1").json() == current


def test_an_unknown_version(client):
    response = client.get("/api/versions/9")
    assert response.status_code == 404
    assert response.json() == {"detail": "Version 9 not found"}


def test_the_current_version_is_the_newest_kept(client):
    add_version(2)
    add_version(3, status="rolled_back")
    assert client.get("/api/versions/current").json()["version"] == 2


def test_the_configuration_lists_the_versions_newest_first(client):
    add_version(2, instructions=INSTRUCTIONS + "Check the dates.\n")
    found = client.get("/api/configuration").json()
    assert [v["version"] for v in found] == [2, 1]
    newest, first = found
    assert (newest["current"], first["current"]) == (True, False)
    assert first["proposed_by"] == first["approved_by"] == "UnderCover"
    assert first["change"] is None
    assert newest["change"]["from_version"] == 1
    added = [
        line["text"]
        for hunk in newest["change"]["instructions"]
        for line in hunk
        if line["kind"] == "added"
    ]
    assert added == ["Check the dates."]
    assert newest["change"]["model"] == ["openai/gpt-6-luna", "openai/gpt-6-luna"]
    assert newest["change"]["reasoning_effort"] == ["low", "medium"]


def test_a_dispatch_records_the_current_version(client):
    add_version(2)
    run_id = client.post("/api/dispatches", json={"n": 3}).json()["run_id"]
    assert client.get(f"/api/runs/{run_id}").json()["version"] == 2


def test_a_rounds_evaluation_records_its_version(client):
    add_version(2)
    open_round(client)
    body = {
        "run_id": "eval-1",
        "n": 3,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "eval_set": "evaluation",
        "tiny": True,
        "version": 1,
        "round_id": ROUND,
    }
    assert client.post("/api/runs/evaluations", json=body).json()["version"] == 1
    unknown = client.post("/api/runs/evaluations", json=body | {"version": 9})
    assert unknown.status_code == 404


def test_version_1s_instructions_work_from_sections(client):
    instructions = client.get("/api/versions/current").json()["instructions"]
    assert "`search_documents`" in instructions
    assert "`read_section`" in instructions
    assert "list_sections" not in instructions
    assert "## 10. How we work out your payment" not in instructions


def test_version_1s_instructions_name_the_context_layer_and_memory(client):
    instructions = client.get("/api/versions/current").json()["instructions"]
    context_layer = [
        "lookup_term",
        "describe_fields",
        "get_plan",
        "get_claim_rules",
        "search_reference_data",
        "search_documents",
        "read_section",
    ]
    for tool in [*context_layer, "search_memory"]:
        assert f"`{tool}`" in instructions
    assert "claims manual section 9" in instructions
    assert "never guess" not in instructions
