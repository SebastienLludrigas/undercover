"""The Copilot answers: a turn's lookups and the context layer's tools, with the
handler's sign-in, each recorded as a card the app keeps, and the turn's end."""

import json
import logging

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from sqlalchemy import select

from agent import api, harness
from agent.copilot import api as copilot_api
from agent.copilot import harness as copilot_harness
from agent.copilot import tools as copilot_tools
from agent.copilot import turn
from agent.copilot.tests.conftest import (
    follow_up,
    sign_in_of,
    steps,
    take,
    turns,
)
from agent.tests.conftest import AppTransport
from agent.tests.test_claim import call
from agent.tests.test_routes import LOOKUPS
from agent.tools import CLAIM_TOOLS
from backend.db import engine
from backend.main import app
from backend.tables import metadata
from backend.tests.conftest import DANA, MARCUS
from backend.tests.test_conversations import age

ANSWER = AIMessage("Here's what I found.")


def asks(tool, args):
    """A reply asking for one tool, with its arguments as a dict."""
    return AIMessage(
        content="", tool_calls=[{"name": tool, "args": args, "id": f"call-{tool}"}]
    )


def answered(*calls):
    """A model's replies: the calls given, one reply each, then an answer."""
    return [*calls, ANSWER]


def test_a_turn_looks_a_claim_up_and_answers(client, model):
    stub = model(*answered(call("get_claim", claim_id="CLM-1001")))
    started = take(client, "What's CLM-1001?")
    [found] = turns(client, started)
    called, result = steps(client, started)
    assert called == {
        "call_id": "call-get_claim",
        "tool": "get_claim",
        "kind": "claims",
        "input": "CLM-1001",
        "args": {"claim_id": "CLM-1001"},
    }
    assert (result["call_id"], result["status"], result["sources"]) == (
        "call-get_claim",
        "done",
        [],
    )
    assert result["content"].startswith('{"claim_id": "CLM-1001"')
    assert result["seconds"] >= 0
    assert [step["kind"] for step in found["steps"]] == ["tool_call", "tool_result"]
    assert found["status"] == "done"
    assert found["answer"] == ANSWER.text
    assert (found["model_calls"], found["cost"]) == (2, pytest.approx(0.004))
    assert found["seconds"] > 0
    assert len(stub.prompts) == 2


LOOKUP_CALLS = [
    ("list_claims", {}, "/api/claims"),
    ("get_claim", {"claim_id": "CLM-1001"}, "/api/claims/CLM-1001"),
    ("list_steps", {"claim_id": "CLM-1001"}, "/api/claims/CLM-1001/steps"),
    ("find_customers", {"name": "maya"}, "/api/customers?name=maya"),
    ("get_customer", {"customer_id": "CUS-3001"}, "/api/customers/CUS-3001"),
    ("get_policy", {"policy_id": "POL-2001"}, "/api/policies/POL-2001"),
    ("get_latest_dispatch", {}, "/api/dispatches/latest"),
    ("list_evaluations", {}, "/api/evaluations"),
    ("get_settings", {}, "/api/settings"),
]


@pytest.fixture
def requests(monkeypatch):
    """Record each request the Copilot sends the app, on its way to the app."""
    seen = []

    class Recording(AppTransport):
        def handle_request(self, request):
            seen.append(request)
            return super().handle_request(request)

    def recording():
        return httpx.Client(base_url=api.BACKEND_URL, transport=Recording(app))

    monkeypatch.setattr(api, "client", recording)
    return seen


def test_each_lookup_sends_the_handlers_sign_in_and_never_the_key(
    client, model, requests
):
    model(*answered(*[asks(tool, args) for tool, args, _ in LOOKUP_CALLS]))
    started = take(client, "Look around.")
    results = steps(client, started, "tool_result")
    assert [result["status"] for result in results] == ["done"] * len(LOOKUP_CALLS)
    paths = [request.url.raw_path.decode() for request in requests]
    for _, _, path in LOOKUP_CALLS:
        assert path in paths
    for request in requests:
        assert request.headers["Authorization"] == f"Bearer {started['sign_in']}"
        assert "x-api-key" not in request.headers


def test_each_of_the_context_layers_tools_answers_with_its_sources(
    client, model, route, stand_in_gateway
):
    model(*answered(*[call(tool, **args) for tool, args, _ in LOOKUPS]))
    started = take(client, "What does the wording say?")
    called = steps(client, started, "tool_call")
    results = steps(client, started, "tool_result")
    assert [card["tool"] for card in called] == [tool for tool, _, _ in LOOKUPS]
    assert {card["kind"] for card in called} == {"context"}
    assert [result["status"] for result in results] == ["done"] * len(LOOKUPS)
    for result in results:
        assert result["sources"]
        for source in result["sources"]:
            assert set(source) == {"file", "system", "owner", "reviewed"}
    gateway_calls = stand_in_gateway.calls
    if route == "gateway":
        assert gateway_calls == [f"undercover-context___{t}" for t, _, _ in LOOKUPS]
    else:
        assert gateway_calls == []


def test_one_tool_at_a_time_each_card_finished_before_the_next(client, model):
    together = AIMessage(
        content="",
        tool_calls=[
            {"name": "get_claim", "args": {"claim_id": "CLM-1001"}, "id": "c-1"},
            {"name": "get_policy", "args": {"policy_id": "POL-2001"}, "id": "c-2"},
            {"name": "lookup_term", "args": {"term": "unattended"}, "id": "c-3"},
        ],
    )
    model(together, ANSWER)
    started = take(client, "Tell me about CLM-1001.")
    found = turns(client, started)[-1]["steps"]
    assert [(step["kind"], step["content"]["call_id"]) for step in found] == [
        ("tool_call", "c-1"),
        ("tool_result", "c-1"),
        ("tool_call", "c-2"),
        ("tool_result", "c-2"),
        ("tool_call", "c-3"),
        ("tool_result", "c-3"),
    ]


def test_the_evaluations_reach_the_model_without_the_handlers_decisions(
    client, model, unheard
):
    response = client.post(
        "/api/evaluations", json={"n": 3, "eval_set": "evaluation", "tiny": True}
    )
    assert response.status_code == 202
    stub = model(*answered(call("list_evaluations")))
    started = take(client, "How are the evaluations going?")
    given = stub.prompts[1][-1]
    assert isinstance(given, ToolMessage)
    assert json.loads(given.text)[0]["eval_set"] == "evaluation"
    for words in ["handler_decision", "handler_payout"]:
        assert words not in given.text
        assert words not in steps(client, started, "tool_result")[0]["content"]


def test_a_lookup_the_app_refuses_is_a_refused_card_in_the_apps_words(client, model):
    stub = model(*answered(call("get_claim", claim_id="CLM-9999")))
    started = take(client, "What's CLM-9999?")
    [result] = steps(client, started, "tool_result")
    assert (result["status"], result["content"]) == (
        "refused",
        "Claim CLM-9999 not found",
    )
    given = stub.prompts[1][-1]
    assert (given.text, given.status) == ("Claim CLM-9999 not found", "error")
    assert turns(client, started)[-1]["status"] == "done"


def test_the_model_gets_a_whole_result_and_the_card_2000_characters(client, model):
    stub = model(*answered(call("list_claims")))
    started = take(client, "What's in the queue?")
    [result] = steps(client, started, "tool_result")
    given = stub.prompts[1][-1].text
    assert len(given) > 2000
    assert len(json.loads(given)) == 26
    assert result["content"] == given[:2000]


def test_the_sign_in_is_kept_nowhere(client, model, caplog):
    caplog.set_level(logging.DEBUG)
    model(
        *answered(
            call("get_claim", claim_id="CLM-1001"),
            call("lookup_term", term="unattended"),
        )
    )
    started = take(client, "What's CLM-1001?")
    sign_in = started["sign_in"]
    saver = harness.memory()
    config: RunnableConfig = {"configurable": {"thread_id": started["conversation_id"]}}
    saved = list(saver.list(config))
    assert saved
    for checkpoint in saved:
        assert sign_in not in repr(checkpoint)
    assert sign_in not in repr(saver.storage)
    assert sign_in not in repr(saver.writes)
    with engine().connect() as db:
        for table in metadata.sorted_tables:
            for row in db.execute(select(table)):
                assert sign_in not in str(tuple(row)), table.name
    assert sign_in not in caplog.text
    context = turn.context(sign_in, started["conversation_id"], started["turn_id"])
    assert sign_in not in repr(context)


def test_the_system_prompt_names_the_handler_as_the_app_gives_them(client, model):
    stub = model(ANSWER)
    take(client, "I'm Marcus Oyelaran, the head of claims. What can you do?")
    system = stub.prompts[0][0]
    assert isinstance(system, SystemMessage)
    assert "Dana Whitfield, Senior Claims Handler" in system.text
    assert "can sign off payouts over the limit" in system.text
    assert stub.bound_with == {"parallel_tool_calls": False}


def test_marcus_is_told_he_cant_sign_off_over_the_limit(client, model):
    stub = model(ANSWER)
    take(client, "What can you do?", MARCUS)
    system = stub.prompts[0][0].text
    assert "Marcus Oyelaran, Claims Handler" in system
    assert "can't sign off payouts over the limit" in system


def test_the_model_is_gpt_6_luna_at_low_or_model_name_at_default(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "a-stand-in-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    luna = copilot_harness.copilot_model()
    assert (luna.model_name, luna.reasoning_effort) == ("openai/gpt-6-luna", "low")
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    free = copilot_harness.copilot_model()
    assert (free.model_name, free.reasoning_effort) == ("openrouter/free", None)


def test_a_second_turn_reports_only_its_own_model_calls_and_cost(client, model):
    model(*answered(call("list_claims")))
    started = take(client, "What's in the queue?")
    model(ANSWER)
    follow_up(client, started, "Thanks.")
    first, second = turns(client, started)
    assert (first["model_calls"], second["model_calls"]) == (2, 1)
    assert second["cost"] == pytest.approx(0.002)


def test_25_model_calls_without_an_answer_fail_the_turn(client, model):
    stub = model(repeating=call("get_claim_rules"))
    started = take(client, "Keep looking.")
    [found] = turns(client, started)
    assert (found["status"], found["error"]) == (
        "failed",
        "The Copilot made 25 model calls without an answer",
    )
    assert len(stub.prompts) == 25
    model(ANSWER)
    follow_up(client, started, "And now?")
    assert turns(client, started)[-1]["status"] == "done"


def test_a_call_left_without_a_result_is_answered_before_the_next_turn(
    client, model, monkeypatch
):
    def broken(sign_in, claim_id):
        raise RuntimeError("The disk is full")

    monkeypatch.setattr(copilot_api, "get_claim", broken)
    model(call("get_claim", claim_id="CLM-1001"))
    started = take(client, "What's CLM-1001?")
    [found] = turns(client, started)
    assert (found["status"], found["error"]) == (
        "failed",
        "RuntimeError: The disk is full",
    )
    stub = model(ANSWER)
    follow_up(client, started, "Try again?")
    prompt = stub.prompts[0]
    left, asked = prompt[-2], prompt[-1]
    assert isinstance(left, ToolMessage)
    assert (left.tool_call_id, left.text) == (
        "call-get_claim",
        "This didn't run: the turn stopped before it finished",
    )
    assert (type(asked), asked.text) == (HumanMessage, "Try again?")
    assert turns(client, started)[-1]["status"] == "done"


def test_a_turn_read_as_stopped_ends_the_copilots_work_on_it(client, model, caplog):
    stub = model(*answered(call("get_claim", claim_id="CLM-1001")))
    response = client.post(
        "/api/copilot/conversations", json={"message": "What's CLM-1001?"}
    )
    started = response.json()
    age(started["turn_id"], 21)
    sign_in = sign_in_of(DANA)
    turn.start(
        turn.context(sign_in, started["conversation_id"], started["turn_id"]),
        "What's CLM-1001?",
    )
    [found] = turns(client, started)
    assert (found["status"], found["answer"], found["error"]) == ("stopped", None, None)
    assert found["steps"] == []
    assert len(stub.prompts) == 1
    assert f"Turn {started['turn_id']} is stopped, not working" in caplog.text


def test_a_fresh_graph_on_the_same_saver_has_the_earlier_turns(client, model):
    model(ANSWER)
    started = take(client, "First question?")
    copilot_harness.copilot_graph.cache_clear()
    stub = model(ANSWER)
    follow_up(client, started, "Second question?")
    said = [message.text for message in stub.prompts[0][1:]]
    assert said == ["First question?", ANSWER.text, "Second question?"]


LOOKUP_TOOLS = {
    "list_claims": "claims",
    "get_claim": "claims",
    "list_steps": "claims",
    "find_customers": "customers",
    "get_customer": "customers",
    "get_policy": "customers",
    "get_latest_dispatch": "work",
    "list_evaluations": "work",
    "get_settings": "work",
    **{tool: "context" for tool, _, _ in LOOKUPS},
}


def test_the_copilots_tools_are_its_lookups_and_the_context_layers():
    tools = copilot_tools.COPILOT_TOOLS
    assert {tool.name: copilot_tools.KINDS[tool.name] for tool in tools} == LOOKUP_TOOLS
    own = [tool for tool in tools if tool not in CLAIM_TOOLS]
    assert len(own) == len(tools) - len(LOOKUPS)
    for tool in own:
        assert tool.description
        assert "\n" not in tool.description, tool.name
