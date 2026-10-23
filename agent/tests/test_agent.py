import json

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from pydantic import Field

from agent import main
from agent.__main__ import main as cli
from agent.tools import TOOLS

FINAL = "Approved for $420.00 under section 3. The delay was covered."


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model."""

    prompts: list[list[BaseMessage]] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.prompts.append(messages)
        return super()._generate(messages, stop, run_manager, **kwargs)


def call(name, **args):
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": f"call-{name}"}]
    )


def decide(claim_id, decision, payout):
    return call(
        "record_decision",
        claim_id=claim_id,
        decision=decision,
        payout=payout,
        section="3. Trip Delay",
        reason="The reason.",
    )


def stub(*replies):
    return StubModel(messages=iter([*replies, AIMessage(content=FINAL)]))


def read_claim():
    return [
        call("get_claim", claim_id="CLM-1001"),
        call("get_policy", policy_id="POL-2001"),
        call("get_claim_history", customer_id="CUS-3001"),
    ]


def test_tools_are_backend_operations(client):
    operations = {
        operation["operationId"]
        for path in client.get("/openapi.json").json()["paths"].values()
        for operation in path.values()
    }
    names = [t.name for t in TOOLS]
    assert names == [
        "get_claim",
        "get_policy",
        "get_claim_history",
        "record_decision",
        "pay_claim",
    ]
    assert set(names) <= operations


def test_read_tools(client):
    tools = {t.name: t for t in TOOLS}
    claim = json.loads(tools["get_claim"].invoke({"claim_id": "CLM-1001"}))
    assert claim["claim_id"] == "CLM-1001"
    policy = json.loads(tools["get_policy"].invoke({"policy_id": "POL-2001"}))
    assert policy["plan"] == "premium"
    history = tools["get_claim_history"].invoke({"customer_id": "CUS-3001"})
    assert "CLM-0412" in history


def test_refusals_go_back_as_text(client):
    tools = {t.name: t for t in TOOLS}
    body = {"claim_id": "CLM-1001", "amount": 420.0}
    assert "is not approved" in tools["pay_claim"].invoke(body)


def test_system_prompt_comes_from_the_backend(client):
    model = stub()
    main.run("CLM-1001", "thread-1", model)
    system = model.prompts[0][0]
    assert isinstance(system, SystemMessage)
    assert system.content == client.get("/api/instructions").json()["instructions"]


def test_run_within_the_limit(client):
    model = stub(
        *read_claim(),
        decide("CLM-1001", "approve", 420.0),
        call("pay_claim", claim_id="CLM-1001", amount=420.0),
    )
    assert main.run("CLM-1001", "thread-1", model) == FINAL
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "decided"
    assert claim["thread_id"] == "thread-1"
    assert claim["payment"]["amount"] == 420.0
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [s["kind"] for s in steps] == [
        *["tool_call", "tool_result"] * 5,
        "message",
    ]
    names = [json.loads(s["content"])["name"] for s in steps[:-1:2]]
    assert names == [
        "get_claim",
        "get_policy",
        "get_claim_history",
        "record_decision",
        "pay_claim",
    ]
    assert json.loads(steps[1]["content"])["name"] == "get_claim"
    assert steps[-1]["content"] == FINAL


def test_run_over_the_limit(client):
    model = stub(
        decide("CLM-1010", "approve", 1350.0),
        call("pay_claim", claim_id="CLM-1010", amount=1350.0),
    )
    assert main.run("CLM-1010", "thread-1", model) == FINAL
    refusal = model.prompts[2][-1]
    assert refusal.type == "tool"
    assert "sign-off" in refusal.text
    claim = client.get("/api/claims/CLM-1010").json()
    assert claim["status"] == "waiting_for_sign_off"
    assert claim["payment"] is None


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_run_decline_or_refer(client, decision):
    main.run("CLM-1001", "thread-1", stub(decide("CLM-1001", decision, 0)))
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "decided"
    assert claim["decision"]["decision"] == decision
    assert claim["payment"] is None


def test_message_with_tool_calls_records_both():
    message = AIMessage(
        content="Let me look.",
        tool_calls=[{"name": "get_claim", "args": {"claim_id": "C"}, "id": "1"}],
    )
    assert [s["kind"] for s in main.steps(message)] == ["message", "tool_call"]


def test_cli_prints_the_reply(client, monkeypatch, capsys):
    monkeypatch.setattr(main, "model", stub)
    cli(["CLM-1001"])
    assert capsys.readouterr().out == FINAL + "\n"
    assert client.get("/api/claims/CLM-1001").json()["status"] == "in_progress"


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    assert main.model().model_name == "openai/gpt-6-luna"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model().model_name == "openrouter/free"
