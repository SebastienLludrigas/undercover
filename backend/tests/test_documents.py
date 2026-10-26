import pytest


def test_policy_wording_sections(client):
    sections = client.get("/api/documents/policy_wording/sections").json()
    assert len(sections) == 12
    assert sections[0] == {"number": 1, "title": "Your plan"}
    assert sections[-1] == {"number": 12, "title": "Definitions"}


def test_claims_manual_sections(client):
    sections = client.get("/api/documents/claims_manual/sections").json()
    assert [s["number"] for s in sections] == list(range(1, 15))
    assert sections[0]["title"] == "Purpose and scope"
    assert sections[-1]["title"] == "Records"


def test_read_section(client):
    section = client.get("/api/documents/claims_manual/sections/10").json()
    assert section["document"] == "claims_manual"
    assert section["number"] == 10
    assert section["title"] == "Meals without receipts"
    assert "$35 per traveler" in section["text"]
    assert "## " not in section["text"]


def test_a_section_ends_at_the_next_heading(client):
    section = client.get("/api/documents/policy_wording/sections/3").json()
    assert section["text"].startswith("We pay when your carrier delays you")
    assert "Baggage Delay" not in section["text"]


@pytest.mark.parametrize("document", ["policy_wording", "claims_manual"])
def test_unknown_section(client, document):
    response = client.get(f"/api/documents/{document}/sections/99")
    assert response.status_code == 404
    assert response.json() == {"detail": f"Section 99 of {document} not found"}


def test_unknown_document(client):
    assert client.get("/api/documents/handbook/sections").status_code == 422
    assert client.get("/api/documents/handbook/sections/1").status_code == 422
