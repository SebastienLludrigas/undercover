import asyncio
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from mangum.types import LambdaCognitoIdentity, LambdaMobileClientContext

from backend import dashboard
from backend.main import app, handler
from backend.tests.conftest import AGENT

INDEX = "<!doctype html><title>UnderCover</title>"
SCRIPT = "console.log('the dashboard');"
NOT_FOUND = {"detail": "Not Found"}


@pytest.fixture
def build(tmp_path, monkeypatch):
    """A stand-in build of the dashboard, with a file beside it that no request may
    read."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX)
    (dist / "assets" / "app.js").write_text(SCRIPT)
    (tmp_path / "secret.txt").write_text("not for the web")
    monkeypatch.setattr(dashboard, "DIST", dist)
    return dist


@pytest.fixture
def web():
    return TestClient(app)


@pytest.mark.usefixtures("build")
@pytest.mark.parametrize("path", ["/", "/claims/CLM-1001", "/scoreboard/run-1"])
def test_a_dashboard_page_gets_the_builds_index(web, path):
    response = web.get(path)
    assert (response.status_code, response.text) == (200, INDEX)
    assert response.headers["content-type"].startswith("text/html")


@pytest.mark.usefixtures("build")
def test_a_head_request_gets_the_index_without_a_body(web):
    response = web.head("/claims/CLM-1001")
    assert (response.status_code, response.text) == (200, "")


@pytest.mark.usefixtures("build")
def test_a_file_of_the_build_is_served(web):
    response = web.get("/assets/app.js")
    assert (response.status_code, response.text) == (200, SCRIPT)
    assert "javascript" in response.headers["content-type"]


@pytest.mark.usefixtures("build")
@pytest.mark.parametrize("path", ["/assets/..%2F..%2Fsecret.txt", "/%2E%2E/secret.txt"])
def test_a_path_that_leaves_the_build_gets_the_index(web, path):
    response = web.get(path)
    assert (response.status_code, response.text) == (200, INDEX)


@pytest.mark.usefixtures("build")
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_an_unknown_api_path_is_a_404_in_json(web, method):
    response = web.request(method, "/api/nothing")
    assert (response.status_code, response.json()) == (404, NOT_FOUND)


@pytest.mark.usefixtures("build")
def test_a_wrong_method_on_a_route_is_still_a_405(web):
    assert web.delete("/api/health").status_code == 405


@pytest.mark.usefixtures("build")
def test_the_api_still_answers(web):
    assert web.get("/api/health").json() == {"status": "ok"}


def test_without_a_build_a_page_is_a_404_in_json(web, tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "DIST", tmp_path / "dist")
    response = web.get("/")
    assert (response.status_code, response.json()) == (404, NOT_FOUND)


@dataclass
class Context:
    """A Lambda invocation's context, which the backend never reads."""

    function_name: str = "undercover"
    function_version: str = "$LATEST"
    invoked_function_arn: str = "arn:aws:lambda:eu-west-2:123456789012:function:x"
    memory_limit_in_mb: int = 512
    aws_request_id: str = "request-1"
    log_group_name: str = "/aws/lambda/undercover"
    log_stream_name: str = "stream-1"
    identity: LambdaCognitoIdentity | None = None
    client_context: LambdaMobileClientContext | None = None

    def get_remaining_time_in_millis(self) -> int:
        return 30_000


@pytest.fixture
def lambda_loop():
    """An event loop for the main thread, as a Lambda runtime's fresh process has,
    which Mangum runs each event on: another test's `anyio.run` leaves none."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield
    asyncio.set_event_loop(None)
    loop.close()


def function_url_event(path, headers=None):
    """A GET as a Lambda Function URL sends it, in the payload format 2.0."""
    host = "abcdefgh.lambda-url.us-east-1.on.aws"
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": host, "x-forwarded-proto": "https", **(headers or {})},
        "requestContext": {
            "domainName": host,
            "http": {
                "method": "GET",
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.7",
                "userAgent": "pytest",
            },
            "requestId": "request-1",
            "routeKey": "$default",
            "stage": "$default",
        },
        "isBase64Encoded": False,
    }


@pytest.mark.usefixtures("build", "client", "lambda_loop")
def test_the_lambda_handler_answers_function_url_events():
    health = handler(function_url_event("/api/health"), Context())
    assert (health["statusCode"], health["body"]) == (200, '{"status":"ok"}')
    keyed = {k.lower(): v for k, v in AGENT.items()}
    found = handler(function_url_event("/api/claims/CLM-1001", keyed), Context())
    assert found["statusCode"] == 200
    assert '"claim_id":"CLM-1001"' in found["body"]
    for page in ["/", "/claims/CLM-1001"]:
        answer = handler(function_url_event(page), Context())
        assert (answer["statusCode"], answer["body"]) == (200, INDEX)
