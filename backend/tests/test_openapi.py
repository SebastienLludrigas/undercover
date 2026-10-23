from fastapi.testclient import TestClient

from backend.main import app

SCHEMA = TestClient(app).get("/openapi.json").json()
OPERATIONS = [
    operation for path in SCHEMA["paths"].values() for operation in path.values()
]


def body_schema(operation):
    content = operation["requestBody"]["content"]["application/json"]
    name = content["schema"]["$ref"].split("/")[-1]
    return SCHEMA["components"]["schemas"][name]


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
            schema = body_schema(operation)
            assert operation["requestBody"]["required"]
            assert set(schema.get("required", [])) == set(schema["properties"])
