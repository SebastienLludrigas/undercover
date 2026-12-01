"""The Copilot's tests: the backend and the context layer in the test process, as
the claim agent's tests serve them, the backend's turns handed to its stand-in
for the Copilot, and each turn run here with a stub model."""

import itertools

import pytest
from pydantic import Field

from agent.copilot import harness as copilot_harness
from agent.copilot import turn
from agent.tests.conftest import (  # noqa: F401
    client,
    judge_calls,
    no_agent_settings,
    no_aws_settings,
    no_database_url,
    no_retry_delay,
    not_ready,
    real_dispatch_retry,
    route,
    security_check,
    servers,
    stand_in_aws,
    stand_in_gateway,
    test_keys,
    unheard,
)
from agent.tests.test_claim import StubModel
from backend.tests.conftest import (  # noqa: F401
    DANA,
    agent_api_key,
    copilot_calls,
    signed_in_as,
)


def sign_in_of(email):
    """A handler's sign-in, the bearer token the app checks."""
    return signed_in_as(email)["Authorization"].removeprefix("Bearer ")


class CopilotStub(StubModel):
    """The Copilot's model, in place of GPT-6 Luna, which keeps how its tools were
    bound."""

    bound_with: dict = Field(default_factory=dict)

    def bind_tools(self, tools, **kwargs):
        self.bound = list(tools)
        self.bound_with = kwargs
        return self


@pytest.fixture(autouse=True)
def fresh_graph():
    """Build the Copilot's graph again for each test, with the test's retry policy."""
    copilot_harness.copilot_graph.cache_clear()
    yield
    copilot_harness.copilot_graph.cache_clear()


@pytest.fixture
def model(monkeypatch):
    """Give the Copilot a stub with the replies given, or a fresh copy of one reply
    over and over, as a model's replies each have an id of their own, and return
    it."""

    def use(*replies, repeating=None):
        found = iter(replies)
        if repeating is not None:
            fresh = {"id": None}
            found = (repeating.model_copy(update=fresh) for _ in itertools.count())
        stub = CopilotStub(messages=found)
        monkeypatch.setattr(copilot_harness, "copilot_model", lambda: stub)
        return stub

    return use


def take(dashboard, message, email=DANA):
    """Send a message as a handler, through the test's client for the dashboard,
    in a new conversation, and run its turn here, as the Copilot does with the
    payload. Returns the app's ids."""
    response = dashboard.post(
        "/api/copilot/conversations",
        json={"message": message},
        headers=signed_in_as(email),
    )
    assert response.status_code == 202, response.text
    started = response.json()
    run(started, message, email)
    return started


def follow_up(dashboard, started, message, email=DANA):
    """Send a message in a conversation, and run its turn here."""
    path = f"/api/copilot/conversations/{started['conversation_id']}/turns"
    response = dashboard.post(
        path, json={"message": message}, headers=signed_in_as(email)
    )
    assert response.status_code == 202, response.text
    found = response.json()
    run(found, message, email)
    return found


def run(started, message, email=DANA):
    """Run a turn as the Copilot does, with a sign-in of the handler's, kept in
    `started` for the test."""
    started["sign_in"] = sign_in_of(email)
    ids = (started["conversation_id"], started["turn_id"])
    turn.start(turn.context(started["sign_in"], *ids), message)


def turns(dashboard, started, email=DANA):
    path = f"/api/copilot/conversations/{started['conversation_id']}"
    return dashboard.get(path, headers=signed_in_as(email)).json()["turns"]


def steps(dashboard, started, kind=None):
    """The steps of the conversation's latest turn, of one kind if given."""
    found = turns(dashboard, started)[-1]["steps"]
    return [step["content"] for step in found if kind in (None, step["kind"])]
