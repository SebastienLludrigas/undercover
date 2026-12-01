"""The app's one way to the Copilot: a turn or an answer handed over on the
laptop or on AgentCore Runtime, in the conversation's session, and what the
handler gets when the Copilot doesn't take it."""

import json
import logging

import httpx
import pytest

from backend import copilot_service
from backend.tests.conftest import copilot_client
from backend.tests.test_agent_service import StandInRuntime, response
from backend.tests.test_conversations import (
    TOKEN,
    answer,
    finish,
    pause,
    send,
    start_conversation,
    turns,
    waiting_turn,
)
from backend.tests.test_invocations import (  # noqa: F401
    CONFLICT,
    clock,
    conflicts,
    real_boto3,  # noqa: F401
)

REAL_CLIENT = copilot_service.client
"""The backend's own client for the Copilot, before the tests' stand-in."""

ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/undercover-copilot"
NOT_RUNNING = "The Copilot isn't running."
NOT_IN_TIME = (
    "The Copilot didn't answer in time. Reload the page to see whether it started."
)


def couldnt(error):
    return f"The Copilot couldn't take the turn: {error}"


def answers(monkeypatch, answer):
    """Make the Copilot answer each request over HTTP with `answer`, and return
    the requests."""
    seen = []

    def copilot(request):
        seen.append(request)
        return answer(request)

    monkeypatch.setattr(copilot_service, "client", copilot_client(copilot))
    return seen


def raising(error):
    def answer(request):
        raise error

    return answer


def answering(status, **body):
    return lambda request: httpx.Response(status, **body)


def test_the_copilot_is_on_port_8081_or_at_undercover_copilot(monkeypatch):
    assert str(REAL_CLIENT().base_url) == "http://127.0.0.1:8081"
    monkeypatch.setenv("UNDERCOVER_COPILOT", "http://copilot.example:9000")
    assert str(REAL_CLIENT().base_url) == "http://copilot.example:9000"


def test_the_laptop_route_posts_the_payload_with_no_key(client, monkeypatch):
    seen = answers(monkeypatch, answering(200, json={"accepted": True}))
    started = start_conversation(client).json()
    [request] = seen
    assert (request.method, request.url.path) == ("POST", "/invocations")
    assert "authorization" not in request.headers
    assert "x-api-key" not in request.headers
    assert json.loads(request.content)["turn_id"] == started["turn_id"]
    timeout = {"connect": 10.0, "read": 10.0, "write": 10.0, "pool": 10.0}
    assert request.extensions["timeout"] == timeout


NOT_TAKEN = {
    "a refusal": (
        answering(200, json={"refused": "Turn 1 isn't the latest"}),
        409,
        "Turn 1 isn't the latest",
    ),
    "a failed connection": (
        raising(httpx.ConnectError("Connection refused")),
        503,
        NOT_RUNNING,
    ),
    "an error answer": (
        answering(500, json={"error": "Boom"}),
        502,
        couldnt("Boom"),
    ),
}


@pytest.mark.parametrize(
    ("copilot", "status", "said"), NOT_TAKEN.values(), ids=NOT_TAKEN
)
def test_a_first_turn_not_taken_fails_with_the_answer(
    client, monkeypatch, copilot, status, said
):
    answers(monkeypatch, copilot)
    response = start_conversation(client)
    assert response.status_code == status
    assert response.json() == {"detail": said}
    [found] = client.get("/api/copilot/conversations").json()
    [turn] = turns(client, found["conversation_id"])
    assert (turn["status"], turn["error"]) == ("failed", said)


@pytest.mark.parametrize(
    ("copilot", "status", "said"), NOT_TAKEN.values(), ids=NOT_TAKEN
)
def test_a_message_not_taken_fails_its_turn(client, monkeypatch, copilot, status, said):
    started = start_conversation(client).json()
    finish(client, started["turn_id"])
    answers(monkeypatch, copilot)
    response = send(client, started["conversation_id"])
    assert response.status_code == status
    second = turns(client, started["conversation_id"])[1]
    assert (second["status"], second["error"]) == ("failed", said)
    answers(monkeypatch, answering(200, json={"accepted": True}))
    assert send(client, started["conversation_id"]).status_code == 202


@pytest.mark.parametrize(
    ("copilot", "status", "said"), NOT_TAKEN.values(), ids=NOT_TAKEN
)
def test_an_answer_not_taken_puts_the_card_back(
    client, monkeypatch, copilot, status, said
):
    started = waiting_turn(client)
    answers(monkeypatch, copilot)
    response = answer(client, started["turn_id"])
    assert response.status_code == status
    assert response.json() == {"detail": said}
    [turn] = turns(client, started["conversation_id"])
    assert turn["status"] == "waiting"
    assert turn["confirmation"]["claim_id"] == "CLM-1010"
    assert (turn["confirmation_answer"], turn["canceled_because"]) == (None, None)
    answers(monkeypatch, answering(200, json={"accepted": True}))
    assert answer(client, started["turn_id"]).status_code == 202


def test_a_timeout_leaves_the_turn_working(client, monkeypatch):
    answers(monkeypatch, raising(httpx.ReadTimeout("Too slow")))
    response = start_conversation(client)
    assert response.status_code == 504
    assert response.json() == {"detail": NOT_IN_TIME}
    [found] = client.get("/api/copilot/conversations").json()
    [turn] = turns(client, found["conversation_id"])
    assert turn["status"] == "working"


def test_an_answer_timing_out_leaves_the_turn_working(client, monkeypatch):
    started = waiting_turn(client)
    answers(monkeypatch, raising(httpx.ReadTimeout("Too slow")))
    assert answer(client, started["turn_id"]).status_code == 504
    [turn] = turns(client, started["conversation_id"])
    assert (turn["status"], turn["confirmation_answer"]) == ("working", "sign_off")


@pytest.fixture
def runtime(monkeypatch):
    """Put the Copilot on AgentCore Runtime, with a stand-in for its client that
    accepts. Returns the stand-in."""
    monkeypatch.setenv("UNDERCOVER_COPILOT_RUNTIME", ARN)
    stand_in = StandInRuntime(lambda: response(200, b'{"accepted": true}'))
    monkeypatch.setattr("backend.invocations.boto3.client", lambda *_, **__: stand_in)
    return stand_in


def test_the_runtime_route_keeps_a_conversation_in_its_session(client, runtime):
    started = waiting_turn(client)
    conversation_id = started["conversation_id"]
    assert answer(client, started["turn_id"]).status_code == 202
    finish(client, started["turn_id"])
    assert send(client, conversation_id).status_code == 202
    other = start_conversation(client).json()
    calls = runtime.calls
    assert [json.loads(call["payload"])["operation"] for call in calls] == [
        "turn",
        "answer",
        "turn",
        "turn",
    ]
    assert {call["agentRuntimeArn"] for call in calls} == {ARN}
    sessions = [call["runtimeSessionId"] for call in calls]
    assert sessions == [conversation_id] * 3 + [other["conversation_id"]]
    assert json.loads(calls[1]["payload"])["sign_in"] == TOKEN


def test_the_runtime_route_retries_a_conflict(client, runtime, clock):  # noqa: F811
    runtime.answer = conflicts(clock, 2)
    assert start_conversation(client).status_code == 202
    assert clock.waits == [1.0, 2.0]
    assert len({call["runtimeSessionId"] for call in runtime.calls}) == 1


def test_a_fourth_conflict_fails_the_turn(client, runtime, clock):  # noqa: F811
    runtime.answer = conflicts(clock, 4)
    response = start_conversation(client)
    assert response.status_code == 502
    assert response.json() == {"detail": couldnt(CONFLICT)}


def test_no_log_line_holds_the_sign_in_on_runtime(
    client,
    monkeypatch,
    caplog,
    real_boto3,  # noqa: F811
):
    monkeypatch.setenv("UNDERCOVER_COPILOT_RUNTIME", ARN)
    caplog.set_level(logging.DEBUG)
    assert start_conversation(client).status_code == 202
    [request] = real_boto3
    assert TOKEN in request.body.decode()
    assert not [line for line in caplog.messages if TOKEN in line]
    assert logging.getLogger("botocore").getEffectiveLevel() >= logging.INFO


def test_a_pause_on_runtime_sends_nothing(client, runtime):
    started = start_conversation(client).json()
    assert pause(client, started["turn_id"], "CLM-1001").status_code == 409
    assert len(runtime.calls) == 1
