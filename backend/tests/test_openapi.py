import pytest
from fastapi.testclient import TestClient

from agent import service
from backend import main


@pytest.fixture(params=["backend", "agent_service", "claim_agent"])
def schema(request, client):
    """The OpenAPI schema of the backend, of the agent's service, then the claim
    agent's own document, which the backend serves to its key or a handler."""
    if request.param == "agent_service":
        return TestClient(service.app).get("/openapi.json").json()
    if request.param == "claim_agent":
        return client.get("/api/agent/openapi.json").json()
    return client.get("/openapi.json").json()


def operations(schema):
    return [
        operation for path in schema["paths"].values() for operation in path.values()
    ]


def component(schema, ref):
    return schema["components"]["schemas"][ref.split("/")[-1]]


def refs(found):
    """The models a schema refers to: itself, its items or each of its options."""
    options = [found, found.get("items", {}), *found.get("oneOf", [])]
    return [option["$ref"] for option in options if "$ref" in option]


def body_models(schema, operation):
    content = operation["requestBody"]["content"]["application/json"]
    return [component(schema, ref) for ref in refs(content["schema"])]


def models_in(schema, model):
    """Yield a body's model and every model nested in its properties."""
    yield model
    for prop in model["properties"].values():
        for ref in refs(prop):
            yield from models_in(schema, component(schema, ref))


def test_every_operation_has_an_id_and_a_one_line_description(schema):
    for operation in operations(schema):
        assert operation["operationId"]
        assert operation["description"]
        assert "\n" not in operation["description"]


def test_every_parameter_is_required(schema):
    for operation in operations(schema):
        for parameter in operation.get("parameters", []):
            assert parameter["required"], parameter["name"]


def test_no_operation_takes_a_header(schema):
    """The key and the sign-in are security schemes, never an operation's input."""
    for operation in operations(schema):
        for parameter in operation.get("parameters", []):
            assert parameter["in"] != "header", parameter["name"]


def test_every_request_body_property_is_required(schema):
    for operation in operations(schema):
        if "requestBody" in operation:
            assert operation["requestBody"]["required"]
            bodies = body_models(schema, operation)
            assert bodies
            for body in bodies:
                for model in models_in(schema, body):
                    assert set(model.get("required", [])) == set(model["properties"])


def test_the_agent_services_operations():
    schema = TestClient(service.app).get("/openapi.json").json()
    found = [op["operationId"] for op in operations(schema)]
    assert found == [
        "start_dispatch",
        "start_evaluation",
        "start_round",
        "decide_proposal",
        "stop_round",
        "resume_claim",
    ]


def test_a_sign_off_has_no_body():
    schema = TestClient(main.app).get("/openapi.json").json()
    operation = schema["paths"]["/api/claims/{claim_id}/sign-off"]["post"]
    assert "requestBody" not in operation
