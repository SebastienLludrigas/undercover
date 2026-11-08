import itertools
import json

import httpx2
import openai
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from pydantic import Field

from agent import claim, harness
from agent.__main__ import main as cli
from agent.tools import CLAIM_TOOLS

FINAL = "Approved for $420.00 under section 3. The delay was covered."
TIMEOUT = openai.APITimeoutError(
    request=httpx2.Request("POST", harness.OPENROUTER_BASE_URL)
)


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model, after
    timing out `errors` times."""

    prompts: list[list[BaseMessage]] = Field(default_factory=list)
    errors: int = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.prompts.append(messages)
        if self.errors:
            self.errors -= 1
            raise TIMEOUT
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


def stub(*replies, errors=0):
    return StubModel(messages=iter([*replies, AIMessage(content=FINAL)]), errors=errors)


def line(description, amount, kind="expense", nights=0):
    return {
        "description": description,
        "amount": amount,
        "quantity": 1,
        "kind": kind,
        "nights": nights,
        "hours": 0,
    }


def work_out_payout():
    lines = [
        line("Airport hotel, one night", 245.0, "hotel", 1),
        line("Dinner and breakfast", 95.0),
        line("Taxis between the airport and the hotel", 80.0),
    ]
    return call(
        "calculate_payout",
        policy_id="POL-2001",
        benefit="trip_delay",
        lines=lines,
        paid_by_others=0,
    )


def approve_and_pay():
    return [
        decide("CLM-1001", "approve", 420.0),
        call("pay_claim", claim_id="CLM-1001", amount=420.0),
    ]


def names(steps, kind="tool_call"):
    return [json.loads(s["content"])["name"] for s in steps if s["kind"] == kind]


@pytest.fixture
def run_id(client):
    client.post("/api/runs", json={"run_id": "run-1", "cap": 2})
    return "run-1"


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(harness, "RETRY_DELAY", 0)


def test_tools_are_backend_operations(client):
    operations = {
        operation["operationId"]
        for path in client.get("/openapi.json").json()["paths"].values()
        for operation in path.values()
    }
    tool_names = [t.name for t in CLAIM_TOOLS]
    assert tool_names == [
        "get_claim",
        "get_policy",
        "get_claim_history",
        "list_sections",
        "read_section",
        "calculate_payout",
        "record_decision",
        "pay_claim",
    ]
    assert set(tool_names) <= operations


def test_read_tools(client):
    tools = {t.name: t for t in CLAIM_TOOLS}
    found = json.loads(tools["get_claim"].invoke({"claim_id": "CLM-1001"}))
    assert found["claim_id"] == "CLM-1001"
    policy = json.loads(tools["get_policy"].invoke({"policy_id": "POL-2001"}))
    assert policy["plan"] == "premium"
    history = tools["get_claim_history"].invoke({"customer_id": "CUS-3001"})
    assert "CLM-0412" in history
    contents = json.loads(tools["list_sections"].invoke({"document": "claims_manual"}))
    assert len(contents) == 14
    body = {"document": "policy_wording", "number": 3}
    assert json.loads(tools["read_section"].invoke(body))["title"] == "Trip Delay"


def test_refusals_go_back_as_text(client, run_id):
    model = stub(call("pay_claim", claim_id="CLM-1001", amount=420.0))
    claim.work_claim("CLM-1001", run_id, model)
    refusal = model.prompts[1][-1]
    assert refusal.type == "tool"
    assert "is not approved" in refusal.text
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert names(steps, "tool_result") == ["pay_claim"]


def test_system_prompt_is_the_claim_instructions(client, run_id):
    model = stub()
    claim.work_claim("CLM-1001", run_id, model)
    system = model.prompts[0][0]
    assert isinstance(system, SystemMessage)
    assert system.content == client.get("/api/instructions").json()["claim"]


def test_work_claim_within_the_limit(client, run_id):
    model = stub(
        call("get_claim", claim_id="CLM-1001"),
        call("get_policy", policy_id="POL-2001"),
        call("get_claim_history", customer_id="CUS-3001"),
        call("list_sections", document="policy_wording"),
        call("read_section", document="policy_wording", number=3),
        work_out_payout(),
        *approve_and_pay(),
    )
    assert claim.work_claim("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "decided"
    assert found["run_id"] == run_id
    assert found["payment"]["amount"] == 420.0
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [s["kind"] for s in steps] == [*["tool_call", "tool_result"] * 8, "message"]
    assert names(steps) == [t.name for t in CLAIM_TOOLS]
    section = json.loads(json.loads(steps[9]["content"])["content"])
    assert (section["document"], section["title"]) == ("policy_wording", "Trip Delay")
    calculation = json.loads(json.loads(steps[11]["content"])["content"])
    assert calculation["payout"] == 420.0
    assert steps[-1]["content"] == FINAL


def test_work_claim_over_the_limit(client, run_id):
    model = stub(
        decide("CLM-1010", "approve", 1350.0),
        call("pay_claim", claim_id="CLM-1010", amount=1350.0),
    )
    line = claim.work_claim("CLM-1010", run_id, model)
    assert line == "CLM-1010  approve  $1,350.00  waiting for sign-off"
    refusal = model.prompts[2][-1]
    assert refusal.type == "tool"
    assert "sign-off" in refusal.text
    found = client.get("/api/claims/CLM-1010").json()
    assert found["status"] == "waiting_for_sign_off"
    assert found["payment"] is None


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_work_claim_decline_or_refer(client, run_id, decision):
    model = stub(decide("CLM-1001", decision, 0))
    line = claim.work_claim("CLM-1001", run_id, model)
    assert line == f"CLM-1001  {decision}  $0.00"
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "decided"
    assert found["payment"] is None


def test_a_model_error_is_retried(client, run_id):
    model = stub(*approve_and_pay(), errors=1)
    assert claim.work_claim("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    assert len(model.prompts) == 4
    assert client.get("/api/claims/CLM-1001").json()["status"] == "decided"


def test_retries_that_run_out_put_the_claim_back(client, run_id):
    line = claim.work_claim("CLM-1001", run_id, stub(errors=4))
    assert line.endswith("back in the queue")
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert steps[0]["content"].startswith("Model call failed after 4 attempts")


def test_no_decision_puts_the_claim_back(client, run_id):
    line = claim.work_claim("CLM-1001", run_id, stub())
    assert line == (
        "CLM-1001  failed: the agent finished without a decision; back in the queue"
    )
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "waiting"
    assert found["attempts"] == 1
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [s["kind"] for s in steps] == ["message", "error"]
    assert steps[-1]["content"] == "the agent finished without a decision"


def test_a_second_failure_leaves_the_claim_for_a_handler(client, run_id):
    claim.work_claim("CLM-1001", run_id, stub())
    line = claim.work_claim("CLM-1001", run_id, stub())
    assert line == (
        "CLM-1001  failed: the agent finished without a decision; left for a handler"
    )
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "left_for_handler"
    assert found["attempts"] == 2


def test_the_recursion_limit_puts_the_claim_back(client, run_id):
    looping = itertools.repeat(call("get_claim", claim_id="CLM-1001"))
    line = claim.work_claim("CLM-1001", run_id, StubModel(messages=looping))
    assert line.startswith("CLM-1001  failed: Recursion limit of 60 reached")
    assert line.endswith("back in the queue")


def test_a_failure_after_the_decision_keeps_it(client, run_id):
    replies = itertools.chain(
        [decide("CLM-1001", "approve", 420.0)],
        itertools.repeat(call("get_claim", claim_id="CLM-1001")),
    )
    line = claim.work_claim("CLM-1001", run_id, StubModel(messages=replies))
    assert line == "CLM-1001  approve  $420.00  not paid"
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "decided"
    assert found["attempts"] == 0


def test_a_claim_beyond_the_cap_is_refused(client, run_id):
    for claim_id in ["CLM-1002", "CLM-1003"]:
        body = {"thread_id": "t", "run_id": run_id}
        client.post(f"/api/claims/{claim_id}/start", json=body)
    line = claim.work_claim("CLM-1001", run_id, stub())
    assert line == "CLM-1001  Run run-1 has reached its cap of 2 claims"
    assert client.get("/api/claims/CLM-1001/steps").json() == []


def test_message_with_tool_calls_records_both():
    message = AIMessage(
        content="Let me look.",
        tool_calls=[{"name": "get_claim", "args": {"claim_id": "C"}, "id": "1"}],
    )
    assert [s["kind"] for s in claim.steps(message)] == ["message", "tool_call"]


def test_cli_works_one_claim_in_a_run_of_its_own(client, monkeypatch, capsys):
    monkeypatch.setattr(harness, "model", lambda: stub(*approve_and_pay()))
    cli(["CLM-1001"])
    assert capsys.readouterr().out == "CLM-1001  approve  $420.00\n"
    run = client.get("/api/runs/latest").json()
    assert run["cap"] == 1
    assert client.get("/api/claims/CLM-1001").json()["run_id"] == run["run_id"]


def test_model(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    default = harness.model()
    assert default.model_name == "deepseek/deepseek-v4.1-flash"
    assert default.reasoning_effort == "low"
    assert default.request_timeout == 120
    assert default.max_retries == 0
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert harness.model().model_name == "openrouter/free"


def test_a_claim_is_one_root_run_in_its_session(client, run_id, recorder):
    claim.work_claim("CLM-1001", run_id, stub(*approve_and_pay()))
    thread_id = client.get("/api/claims/CLM-1001").json()["thread_id"]
    assert recorder.roots == [f"CLM-1001-{thread_id}"]


def test_no_tracing_without_langfuse_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    assert harness.tracing() == []
