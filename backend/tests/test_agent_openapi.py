from fastapi.testclient import TestClient

from backend.main import app
from backend.tests.conftest import AGENT, DANA, signed_in_as

DOCUMENT = "/api/agent/openapi.json"

SIX = {
    "get_claim",
    "get_policy",
    "get_claim_history",
    "calculate_payout",
    "record_decision",
    "pay_claim",
}


def document(client):
    return client.get(DOCUMENT).json()


def operations(found):
    return [
        (path, method, operation)
        for path, item in found["paths"].items()
        for method, operation in item.items()
    ]


def test_the_document_holds_the_claim_agents_six_operations(client):
    found = document(TestClient(app, headers=AGENT))
    assert sorted(op["operationId"] for _, _, op in operations(found)) == sorted(SIX)


def test_the_app_no_longer_serves_the_documents_sections(client):
    agent = TestClient(app, headers=AGENT)
    assert agent.get("/api/documents/claims_manual/sections").status_code == 404
    assert agent.get("/api/documents/claims_manual/sections/14").status_code == 404


def test_each_operation_is_the_backends_own_without_its_security(client):
    full = client.get("/openapi.json").json()
    for path, method, operation in operations(document(client)):
        assert "security" not in operation
        backends = dict(full["paths"][path][method])
        del backends["security"]
        assert operation == backends


def test_the_document_names_no_server_and_no_security_scheme(client):
    found = document(client)
    assert "servers" not in found
    assert "securitySchemes" not in found["components"]


def test_the_payment_keeps_its_amount(client):
    found = document(client)
    payment = found["paths"]["/api/claims/{claim_id}/payment"]["post"]
    body = payment["requestBody"]["content"]["application/json"]["schema"]
    model = found["components"]["schemas"][body["$ref"].split("/")[-1]]
    assert model["required"] == ["amount"]
    assert list(model["properties"]) == ["amount"]


def test_a_handler_reads_the_document_too(client):
    response = TestClient(app, headers=signed_in_as(DANA)).get(DOCUMENT)
    assert response.status_code == 200


def test_the_document_needs_the_key_or_a_sign_in(client):
    assert TestClient(app).get(DOCUMENT).status_code == 401
