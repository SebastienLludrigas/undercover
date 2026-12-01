"""Asking an AgentCore app on AgentCore Runtime: a conflict while Runtime starts
or stops the session is retried while another try can still end in time, and no
log line holds a payload."""

import json
import logging

import boto3
import pytest
from botocore import exceptions as aws
from botocore.awsrequest import AWSResponse
from fastapi import HTTPException

from backend import agent_service, invocations
from backend.tests.test_agent_service import (
    ARN,
    DISPATCH,
    couldnt,
    response,
    runtime,  # noqa: F401
)

CONFLICT = aws.ClientError(
    {"Error": {"Code": "RetryableConflictException", "Message": "Starting"}},
    "InvokeAgentRuntime",
)


class Clock:
    """A clock of the test's own: waiting moves it on at once."""

    def __init__(self):
        self.now = 0.0
        self.waits = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    found = Clock()
    monkeypatch.setattr(invocations, "clock", found.time)
    monkeypatch.setattr(invocations, "sleep", found.sleep)
    return found


def conflicts(clock, count, seconds=0.0):
    """Answer `count` conflicts, each after `seconds`, then accept."""
    left = [count]

    def answer():
        clock.now += seconds
        if left[0]:
            left[0] -= 1
            raise CONFLICT
        return response(200, b'{"accepted": true}')

    return answer


def outcome():
    try:
        return agent_service.ask(DISPATCH)
    except HTTPException as error:
        return (error.status_code, error.detail)


def test_a_conflict_is_retried_after_1_2_and_4_seconds(runtime, clock):  # noqa: F811
    stand_in, _ = runtime
    stand_in.answer = conflicts(clock, 3)
    assert outcome() == {"accepted": True}
    assert clock.waits == [1, 2, 4]
    assert len(stand_in.calls) == 4


def test_a_fourth_conflict_isnt_taken(runtime, clock):  # noqa: F811
    stand_in, _ = runtime
    stand_in.answer = conflicts(clock, 4)
    assert outcome() == (502, couldnt(CONFLICT))
    assert len(stand_in.calls) == 4


def test_conflicts_are_retried_only_while_a_try_can_end_in_25_seconds(
    runtime,  # noqa: F811
    clock,
):
    stand_in, _ = runtime
    stand_in.answer = conflicts(clock, 4, seconds=6.0)
    assert outcome() == (502, couldnt(CONFLICT))
    assert clock.waits == [1]
    assert len(stand_in.calls) == 2


def test_another_client_error_is_tried_once(runtime, clock):  # noqa: F811
    stand_in, _ = runtime
    error = aws.ClientError(
        {"Error": {"Code": "ValidationException", "Message": "Bad"}},
        "InvokeAgentRuntime",
    )

    def answer():
        raise error

    stand_in.answer = answer
    assert outcome() == (502, couldnt(error))
    assert clock.waits == []


SIGN_IN = "eyJ-a-fake-sign-in-of-a-handler"


class Raw:
    """A raw answer from the network, as botocore streams it."""

    def __init__(self, body):
        self.body = body

    def stream(self, **kwargs):
        yield self.body

    def read(self, *args, **kwargs):
        return self.body


@pytest.fixture
def real_boto3(monkeypatch):
    """The real boto3 client, with fake credentials, and only the send stubbed,
    so botocore handles the request as it would on Lambda. Returns the requests
    sent, which go nowhere."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAFAKEFAKEFAKEFAKE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fake-secret")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    sent = []
    real_client = boto3.client

    def answer(request, **kwargs):
        sent.append(request)
        headers = {"Content-Type": "application/json"}
        return AWSResponse(request.url, 200, headers, Raw(b'{"accepted": true}'))

    def make(service, **settings):
        made = real_client(service, **settings)
        made.meta.events.register("before-send", answer)
        return made

    monkeypatch.setattr("backend.invocations.boto3.client", make)
    return sent


def test_no_log_line_holds_the_payload_on_runtime(monkeypatch, caplog, real_boto3):
    monkeypatch.setenv("UNDERCOVER_AGENT_RUNTIME", ARN)
    caplog.set_level(logging.DEBUG)
    payload = {"operation": "turn", "sign_in": SIGN_IN}
    assert agent_service.ask(payload) == {"accepted": True}
    [request] = real_boto3
    assert SIGN_IN in request.body.decode()
    assert not [line for line in caplog.messages if SIGN_IN in line]
    assert logging.getLogger("botocore").getEffectiveLevel() >= logging.INFO
    assert json.loads(request.body) == payload
