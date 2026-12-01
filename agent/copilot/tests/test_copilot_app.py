"""The Copilot as an AgentCore app: its payloads, the checks before it takes a
turn, getting ready, /ping while a turn works, and the whole loop with the app."""

import importlib
import json
import random
import sys
import threading

import httpx
import pytest
from bedrock_agentcore.identity import auth as identity
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from pydantic import Field

import agent.copilot
from agent import api, credentials, harness
from agent.copilot import api as copilot_api
from agent.copilot import entrypoint as copilot_entrypoint
from agent.copilot import harness as copilot_harness
from agent.copilot.tests.conftest import (
    CopilotStub,
    invoke_copilot,
    payload_of,
    ping_copilot,
    settle_copilot,
    sign_in_of,
    turns,
)
from agent.tests.conftest import SettlingTransport
from agent.tests.test_claim import call
from backend import copilot_service
from backend.tests.conftest import DANA, MARCUS, signed_in_as
from backend.tests.test_conversations import hold

ANSWER = AIMessage("Here's what I found.")
HEALTH = {"operation": "health"}
CONVERSATION_ID = "c" * 36


def test_importing_the_app_opens_nothing(monkeypatch):
    def opened(*args, **kwargs):
        raise AssertionError("Opened at import")

    monkeypatch.setattr(harness, "open_pool", opened)
    monkeypatch.setattr(identity, "IdentityClient", opened)
    monkeypatch.setattr(api, "client", opened)
    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/undercover")
    monkeypatch.setenv("AGENTCORE_CREDENTIAL_OPENROUTER_API_KEY_NAME", "openrouter")
    monkeypatch.delitem(sys.modules, "agent.copilot.entrypoint")
    monkeypatch.setattr(agent.copilot, "entrypoint", copilot_entrypoint)
    threads = threading.active_count()
    fresh = importlib.import_module("agent.copilot.entrypoint")
    assert threading.active_count() == threads
    with TestClient(fresh.app) as started:
        assert started.get("/ping").json()["status"] == "Healthy"


@pytest.mark.usefixtures("client")
def test_a_health_check_is_healthy():
    assert invoke_copilot(HEALTH).json() == {"healthy": True}


class HeldStub(CopilotStub):
    """The Copilot's model, held on its first call until the test releases it."""

    entered: threading.Event = Field(default_factory=threading.Event)
    release: threading.Event = Field(default_factory=threading.Event)

    def _generate(self, *args, **kwargs):
        self.entered.set()
        assert self.release.wait(5)
        return super()._generate(*args, **kwargs)


def test_a_turn_is_accepted_at_once_and_worked_on_a_thread(
    client, copilot_calls, monkeypatch
):
    stub = HeldStub(messages=iter([ANSWER]))
    monkeypatch.setattr(copilot_harness, "copilot_model", lambda: stub)
    client.post("/api/copilot/conversations", json={"message": "Hello?"})
    payload = payload_of(copilot_calls)
    assert invoke_copilot(payload).json() == {"accepted": True}
    assert stub.entered.wait(5)
    assert ping_copilot() == "HealthyBusy"
    stub.release.set()
    settle_copilot()
    [found] = turns(client, payload)
    assert (found["status"], found["answer"]) == ("done", ANSWER.text)


def test_ping_is_healthy_once_a_turn_has_failed_even_when_the_app_refuses_it(
    client, copilot_calls, model, monkeypatch
):
    model()
    client.post("/api/copilot/conversations", json={"message": "Hello?"})
    payload = payload_of(copilot_calls)

    def refused(sign_in, turn_id, error, seconds):
        request = httpx.Request("POST", "http://backend/api/copilot/turns/1/failure")
        response = httpx.Response(
            409, json={"detail": "Turn 1 is done"}, request=request
        )
        raise httpx.HTTPStatusError("409", request=request, response=response)

    monkeypatch.setattr(copilot_api, "fail_turn", refused)
    assert invoke_copilot(payload).json() == {"accepted": True}
    settle_copilot()
    assert ping_copilot() == "Healthy"


def a_turn(conversation_id=CONVERSATION_ID, **changes):
    """A turn's payload, with Dana's sign-in, and any changes."""
    return {
        "operation": "turn",
        "conversation_id": conversation_id,
        "turn_id": 1,
        "message": "What's CLM-1001? keep-this-out",
        "sign_in": sign_in_of(DANA),
    } | changes


def an_answer(**changes):
    return {
        "operation": "answer",
        "conversation_id": CONVERSATION_ID,
        "turn_id": 1,
        "answer": "sign_off",
        "changed": False,
        "sign_in": sign_in_of(DANA),
    } | changes


WRONG = {
    "unknown": (
        {"operation": "work_run", "run_id": "run-1"},
        "Input tag 'work_run' found using 'operation' does not match any of the "
        "expected tags: 'health', 'turn', 'answer'",
    ),
    "missing": (
        {k: v for k, v in a_turn().items() if k != "turn_id"},
        "turn_id: Field required",
    ),
    "wrong type": (a_turn(turn_id="1"), "turn_id: Input should be a valid integer"),
    "not a boolean": (
        an_answer(changed="no"),
        "changed: Input should be a valid boolean",
    ),
    "not an answer": (
        an_answer(answer="pay"),
        "answer: Input should be 'sign_off' or 'cancel'",
    ),
    "extra": (a_turn(n=3), "n: Extra inputs are not permitted"),
    "32 characters": (
        a_turn("c" * 32),
        "conversation_id: String should have at least 33 characters",
    ),
    "101 characters": (
        a_turn("c" * 101),
        "conversation_id: String should have at most 100 characters",
    ),
    "other characters": (
        a_turn("c" * 35 + "_"),
        "conversation_id: String should match pattern '^[A-Za-z0-9-]+$'",
    ),
}


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize(("payload", "error"), WRONG.values(), ids=WRONG.keys())
def test_a_payload_that_isnt_an_operation_is_a_400_that_says_why(payload, error):
    answer = invoke_copilot(payload)
    assert (answer.status_code, answer.json()) == (400, {"error": error})
    assert sign_in_of(DANA) not in answer.text
    assert "keep-this-out" not in answer.text


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize("payload", [a_turn(), an_answer()], ids=["turn", "answer"])
def test_every_operations_inputs_are_required(payload):
    for name in set(payload) - {"operation"}:
        answer = invoke_copilot({k: v for k, v in payload.items() if k != name})
        assert (answer.status_code, answer.json()) == (
            400,
            {"error": f"{name}: Field required"},
        ), name


def started_turn(client, copilot_calls, email=DANA):
    """Start a conversation through the app as a handler, and return the payload
    the app handed the Copilot."""
    body = {"message": "What's CLM-1001?"}
    client.post("/api/copilot/conversations", json=body, headers=signed_in_as(email))
    return payload_of(copilot_calls)


def test_a_sign_in_the_app_refuses_is_refused_before_any_model_call(
    client, copilot_calls, model
):
    stub = model(ANSWER)
    payload = started_turn(client, copilot_calls) | {"sign_in": "not-a-sign-in"}
    answer = invoke_copilot(payload).json()
    assert set(answer) == {"refused"}
    assert stub.prompts == []


def test_another_handlers_conversation_is_refused(client, copilot_calls, model):
    stub = model(ANSWER)
    payload = started_turn(client, copilot_calls) | {"sign_in": sign_in_of(MARCUS)}
    conversation_id = payload["conversation_id"]
    assert invoke_copilot(payload).json() == {
        "refused": f"Conversation {conversation_id} not found"
    }
    assert stub.prompts == []


def test_a_turn_that_isnt_the_latest_working_one_is_refused(
    client, copilot_calls, model
):
    stub = model(ANSWER)
    payload = started_turn(client, copilot_calls)
    assert invoke_copilot(payload | {"turn_id": 99}).json() == {
        "refused": "Turn 99 isn't the conversation's latest working turn"
    }
    assert stub.prompts == []


def test_a_conversation_with_a_turn_working_here_is_refused_and_another_accepted(
    client, copilot_calls, monkeypatch
):
    stub = HeldStub(messages=iter([ANSWER, ANSWER]))
    monkeypatch.setattr(copilot_harness, "copilot_model", lambda: stub)
    payload = started_turn(client, copilot_calls)
    assert invoke_copilot(payload).json() == {"accepted": True}
    assert stub.entered.wait(5)
    conversation_id = payload["conversation_id"]
    assert invoke_copilot(payload).json() == {
        "refused": f"Conversation {conversation_id} has a turn still working"
    }
    other = started_turn(client, copilot_calls)
    assert invoke_copilot(other).json() == {"accepted": True}
    stub.release.set()
    settle_copilot()


def test_an_app_the_copilot_cant_reach_is_a_503(client, copilot_calls, monkeypatch):
    payload = started_turn(client, copilot_calls)

    def unreachable(request):
        raise httpx.ConnectError("Connection refused", request=request)

    monkeypatch.setattr(
        api,
        "client",
        lambda: httpx.Client(
            base_url=api.BACKEND_URL, transport=httpx.MockTransport(unreachable)
        ),
    )
    answer = invoke_copilot(payload)
    assert answer.status_code == 503
    assert answer.json()["error"].startswith("The Copilot can't reach the app")


def test_the_app_records_a_turn_the_copilot_refuses_as_failed(
    client, model, monkeypatch
):
    stub = model(ANSWER)

    def tampered(request):
        payload = json.loads(request.content) | {"sign_in": sign_in_of(MARCUS)}
        answer = invoke_copilot(payload)
        return httpx.Response(answer.status_code, json=answer.json())

    monkeypatch.setattr(
        copilot_service,
        "client",
        lambda: httpx.Client(
            base_url="http://copilot", transport=httpx.MockTransport(tampered)
        ),
    )
    response = client.post("/api/copilot/conversations", json={"message": "Hi?"})
    [started] = client.get("/api/copilot/conversations").json()
    reason = f"Conversation {started['conversation_id']} not found"
    assert (response.status_code, response.json()) == (409, {"detail": reason})
    [found] = turns(client, started)
    assert (found["status"], found["error"]) == ("failed", reason)
    assert stub.prompts == []


def test_on_runtime_getting_ready_fetches_only_the_copilots_settings_once(
    on_runtime, monkeypatch
):
    values, fetched, opened = on_runtime
    seeds = []
    monkeypatch.setattr(random, "seed", lambda *args: seeds.append(args))
    assert invoke_copilot(HEALTH).json() == {"healthy": True}
    assert sorted(fetched) == ["database", "openrouter"]
    assert (seeds, opened) == ([()], [values["database"]])
    assert invoke_copilot(HEALTH).json() == {"healthy": True}
    assert (len(fetched), len(opened), len(seeds)) == (2, 1, 1)


def test_when_getting_ready_fails_the_next_request_tries_again(on_runtime, monkeypatch):
    stand_in = credentials.requires_api_key

    def failing(*, provider_name):
        raise RuntimeError("Identity is unavailable")

    monkeypatch.setattr(credentials, "requires_api_key", failing)
    failed = invoke_copilot(HEALTH)
    assert failed.status_code == 503
    assert failed.json() == {
        "error": "The Copilot couldn't get ready: Identity is unavailable"
    }
    monkeypatch.setattr(credentials, "requires_api_key", stand_in)
    assert invoke_copilot(HEALTH).json() == {"healthy": True}


def test_the_whole_loop_through_the_app_answers_and_signs_off(
    client, model, unheard, monkeypatch
):
    monkeypatch.setattr(
        copilot_service,
        "client",
        lambda: httpx.Client(
            base_url="http://copilot",
            transport=SettlingTransport(copilot_entrypoint.app),
        ),
    )
    model(call("get_claim", claim_id="CLM-1001"), ANSWER)
    response = client.post(
        "/api/copilot/conversations", json={"message": "What's CLM-1001?"}
    )
    started = response.json()
    [found] = turns(client, started)
    assert (found["status"], found["answer"]) == ("done", ANSWER.text)
    assert [step["kind"] for step in found["steps"]] == ["tool_call", "tool_result"]
    hold(client)
    sign_off = AIMessage(
        "",
        tool_calls=[
            {"name": "sign_off_claim", "args": {"claim_id": "CLM-1010"}, "id": "s-1"}
        ],
    )
    model(sign_off, AIMessage("Signed off and paid."))
    path = f"/api/copilot/conversations/{started['conversation_id']}/turns"
    second = client.post(path, json={"message": "Sign off CLM-1010."}).json()
    assert turns(client, started)[-1]["status"] == "waiting"
    answer_path = f"/api/copilot/turns/{second['turn_id']}/answer"
    assert client.post(answer_path, json={"answer": "sign_off"}).status_code == 202
    assert turns(client, started)[-1]["answer"] == "Signed off and paid."
    claim = client.get("/api/claims/CLM-1010").json()
    assert claim["payment"]["amount"] == 1350.0
