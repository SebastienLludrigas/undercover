import io
import json

import httpx
import pytest
from botocore import exceptions as aws
from botocore.response import StreamingBody
from fastapi import HTTPException

from backend import agent_service, invocations
from backend.tests.conftest import API_KEY, agent_client
from backend.tests.test_runs import running_dispatch
from backend.tests.test_workflow import held, sign_off

REAL_CLIENT = agent_service.client
"""The backend's own client for the agent, before the tests' stand-in."""

DISPATCH = {"operation": "start_dispatch", "n": 3}
ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/undercover-agent"
NOT_RUNNING = "The agent's service isn't running."
NOT_IN_TIME = (
    "The agent didn't answer in time. Reload the page to see whether it started."
)


def couldnt(error):
    return f"The agent couldn't take the work: {error}"


def answers(monkeypatch, answer):
    """Make the agent answer each request over HTTP with `answer`, and return the
    requests."""
    seen = []

    def agent(request):
        seen.append(request)
        return answer(request)

    monkeypatch.setattr(agent_service, "client", agent_client(agent))
    return seen


def raising(error):
    def answer(request):
        raise error

    return answer


def answering(status, **body):
    return lambda request: httpx.Response(status, **body)


def outcome(payload=DISPATCH):
    """What `ask` gives: the agent's acceptance, or the error raised, with
    whether it counts as not taken."""
    try:
        return agent_service.ask(payload)
    except HTTPException as error:
        return (
            error.status_code,
            error.detail,
            isinstance(error, invocations.NotTaken),
        )


def test_the_agent_is_on_port_8080_or_at_undercover_agent(monkeypatch):
    assert str(REAL_CLIENT().base_url) == "http://127.0.0.1:8080"
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://agent.example:9000")
    assert str(REAL_CLIENT().base_url) == "http://agent.example:9000"


def test_the_laptop_route_posts_the_payload_with_the_key_as_a_bearer(monkeypatch):
    seen = answers(monkeypatch, answering(200, json={"accepted": True}))
    assert agent_service.ask(DISPATCH) == {"accepted": True}
    [request] = seen
    assert (request.method, request.url.path) == ("POST", "/invocations")
    assert request.headers["Authorization"] == f"Bearer {API_KEY}"
    assert json.loads(request.content) == DISPATCH
    timeout = {"connect": 10.0, "read": 10.0, "write": 10.0, "pool": 10.0}
    assert request.extensions["timeout"] == timeout


LAPTOP = {
    "a refusal": (
        answering(200, json={"refused": "A dispatch is running"}),
        (409, "A dispatch is running", True),
    ),
    "a failed connection": (
        raising(httpx.ConnectError("Connection refused")),
        (503, NOT_RUNNING, True),
    ),
    "a connection that timed out": (
        raising(httpx.ConnectTimeout("timed out")),
        (503, NOT_RUNNING, True),
    ),
    "no connection free": (
        raising(httpx.PoolTimeout("timed out")),
        (503, NOT_RUNNING, True),
    ),
    "an error answer": (
        answering(500, json={"error": "timed out"}),
        (502, couldnt("timed out"), True),
    ),
    "a refused key": (
        answering(401, json={"error": "This needs the agent's API key"}),
        (502, couldnt("This needs the agent's API key"), True),
    ),
    "a timeout": (
        raising(httpx.ReadTimeout("timed out")),
        (504, NOT_IN_TIME, False),
    ),
    "a cut-off answer": (
        raising(httpx.RemoteProtocolError("peer closed connection")),
        (504, NOT_IN_TIME, False),
    ),
}


@pytest.mark.parametrize(("answer", "expected"), LAPTOP.values(), ids=LAPTOP.keys())
def test_the_laptop_routes_outcomes(monkeypatch, answer, expected):
    answers(monkeypatch, answer)
    assert outcome() == expected


@pytest.mark.parametrize(("answer", "expected"), LAPTOP.values(), ids=LAPTOP.keys())
def test_a_start_passes_the_outcome_on_and_stops_the_run_not_taken(
    client, monkeypatch, answer, expected
):
    answers(monkeypatch, answer)
    response = client.post("/api/dispatches", json={"n": 3})
    status, detail, not_taken = expected
    assert (response.status_code, response.json()) == (status, {"detail": detail})
    latest = client.get("/api/dispatches/latest").json()
    assert latest["status"] == ("stopped" if not_taken else "running")


NEITHER = {
    "not accepted": '{"accepted": false}',
    "a run's id": '{"run_id": "stand-in"}',
    "not JSON": "Accepted",
}


@pytest.mark.parametrize("body", NEITHER.values(), ids=NEITHER.keys())
def test_on_the_laptop_an_answer_neither_accepted_nor_refused_isnt_taken(
    monkeypatch, body
):
    answers(monkeypatch, answering(200, text=body))
    assert outcome() == (502, couldnt(body), True)


class StandInRuntime:
    """A stand-in for boto3's bedrock-agentcore client, which records each call
    and answers it with `answer`."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def invoke_agent_runtime(self, **call):
        self.calls.append(call)
        return self.answer()


@pytest.fixture
def runtime(monkeypatch):
    """Put the app's agent on AgentCore Runtime, with a stand-in for its client
    that accepts. Returns the stand-in and the clients made."""
    monkeypatch.setenv("UNDERCOVER_AGENT_RUNTIME", ARN)
    stand_in = StandInRuntime(lambda: response(200, b'{"accepted": true}'))
    made = []

    def make(service, **settings):
        made.append((service, settings))
        return stand_in

    monkeypatch.setattr("backend.invocations.boto3.client", make)
    return stand_in, made


def response(status, body, length=None):
    """Runtime's answer: its status and a body to stream."""
    streamed = StreamingBody(io.BytesIO(body), len(body) if length is None else length)
    return {
        "statusCode": status,
        "response": streamed,
        "contentType": "application/json",
    }


def test_the_runtime_route_invokes_the_runtime_with_the_payload(runtime):
    stand_in, made = runtime
    assert agent_service.ask(DISPATCH) == {"accepted": True}
    assert agent_service.ask(DISPATCH) == {"accepted": True}
    first, second = stand_in.calls
    assert set(first) == {"agentRuntimeArn", "runtimeSessionId", "payload"}
    assert (first["agentRuntimeArn"], json.loads(first["payload"])) == (ARN, DISPATCH)
    assert len(first["runtimeSessionId"]) >= 33
    assert first["runtimeSessionId"] != second["runtimeSessionId"]
    [(service, settings), _] = made
    config = settings["config"]
    assert service == "bedrock-agentcore"
    assert config.retries["total_max_attempts"] == 1
    assert (config.connect_timeout, config.read_timeout) == (2, 15)


def fails(error):
    def answer():
        raise error

    return answer


CLIENT_ERROR = aws.ClientError(
    {"Error": {"Code": "ValidationException", "Message": "Bad payload"}},
    "InvokeAgentRuntime",
)
RUNTIME = {
    "a refusal": (
        lambda: response(200, b'{"refused": "A dispatch is running"}'),
        (409, "A dispatch is running", True),
    ),
    "no endpoint": (
        fails(aws.EndpointConnectionError(endpoint_url="https://runtime")),
        (503, NOT_RUNNING, True),
    ),
    "a client error": (fails(CLIENT_ERROR), (502, couldnt(CLIENT_ERROR), True)),
    "a 400": (
        lambda: response(400, b'{"error": "Bad payload"}'),
        (502, couldnt("Bad payload"), True),
    ),
    "a 500": (
        lambda: response(500, b'{"error": "timed out"}'),
        (502, couldnt("timed out"), True),
    ),
    "a 500 whose body accepts": (
        lambda: response(500, b'{"accepted": true}'),
        (502, couldnt('{"accepted": true}'), True),
    ),
    "a timeout": (
        fails(aws.ReadTimeoutError(endpoint_url="https://runtime")),
        (504, NOT_IN_TIME, False),
    ),
    "a closed connection": (
        fails(aws.ConnectionClosedError(endpoint_url="https://runtime")),
        (504, NOT_IN_TIME, False),
    ),
    "a cut-off answer": (
        lambda: response(200, b'{"accepted": true}', length=99),
        (504, NOT_IN_TIME, False),
    ),
}


@pytest.mark.parametrize(("answer", "expected"), RUNTIME.values(), ids=RUNTIME.keys())
def test_the_runtime_routes_outcomes(runtime, answer, expected):
    stand_in, _ = runtime
    stand_in.answer = answer
    assert outcome() == expected


@pytest.mark.parametrize("body", NEITHER.values(), ids=NEITHER.keys())
def test_on_runtime_an_answer_neither_accepted_nor_refused_isnt_taken(runtime, body):
    stand_in, _ = runtime
    stand_in.answer = lambda: response(200, body.encode())
    assert outcome() == (502, couldnt(body), True)


def test_a_sign_off_on_runtime_asks_the_agent_to_resume_the_claim(client, runtime):
    stand_in, _ = runtime
    running_dispatch(client)
    held(client)
    assert sign_off(client, "CLM-1010").status_code == 200
    [call] = stand_in.calls
    resume = {"operation": "resume_claim", "claim_id": "CLM-1010"}
    assert json.loads(call["payload"]) == resume
