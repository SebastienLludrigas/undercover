from fastapi.testclient import TestClient

from backend.main import app

SCHEMA = TestClient(app).get("/openapi.json").json()
OPERATIONS = [
    operation for path in SCHEMA["paths"].values() for operation in path.values()
]


def component(ref):
    return SCHEMA["components"]["schemas"][ref.split("/")[-1]]


def body_schema(operation):
    content = operation["requestBody"]["content"]["application/json"]
    return component(content["schema"]["$ref"])


def models_in(schema):
    """Yield a body's model and every model nested in its properties."""
    yield schema
    for prop in schema["properties"].values():
        ref = prop.get("$ref") or prop.get("items", {}).get("$ref")
        if ref:
            yield from models_in(component(ref))


def test_every_operation_has_an_id_and_a_one_line_description():
    for operation in OPERATIONS:
        assert operation["operationId"]
        assert operation["description"]
        assert "\n" not in operation["description"]


def test_every_parameter_is_required():
    for operation in OPERATIONS:
        for parameter in operation.get("parameters", []):
            assert parameter["required"], parameter["name"]


def test_every_request_body_property_is_required():
    for operation in OPERATIONS:
        if "requestBody" in operation:
            assert operation["requestBody"]["required"]
            for schema in models_in(body_schema(operation)):
                assert set(schema.get("required", [])) == set(schema["properties"])
