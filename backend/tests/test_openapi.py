import pytest
from fastapi.testclient import TestClient

from agent import service
from backend import main


@pytest.fixture(params=[main.app, service.app], ids=["backend", "agent_service"])
def schema(request):
    """The OpenAPI schema of the backend, then of the agent's service."""
    return TestClient(request.param).get("/openapi.json").json()


def operations(schema):
    return [
        operation for path in schema["paths"].values() for operation in path.values()
    ]


def component(schema, ref):
    return schema["components"]["schemas"][ref.split("/")[-1]]


def body_schema(schema, operation):
    content = operation["requestBody"]["content"]["application/json"]
    return component(schema, content["schema"]["$ref"])


def models_in(schema, model):
    """Yield a body's model and every model nested in its properties."""
    yield model
    for prop in model["properties"].values():
        ref = prop.get("$ref") or prop.get("items", {}).get("$ref")
        if ref:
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


def test_every_request_body_property_is_required(schema):
    for operation in operations(schema):
        if "requestBody" in operation:
            assert operation["requestBody"]["required"]
            for model in models_in(schema, body_schema(schema, operation)):
                assert set(model.get("required", [])) == set(model["properties"])


def test_the_agent_services_operations():
    schema = TestClient(service.app).get("/openapi.json").json()
    found = [op["operationId"] for op in operations(schema)]
    assert found == ["start_dispatch", "start_evaluation", "resume_claim"]
