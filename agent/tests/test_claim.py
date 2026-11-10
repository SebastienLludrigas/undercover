import itertools
import json

import httpx
import httpx2
import openai
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field
from sqlalchemy import Table, select, update

from agent import api, claim, harness
from agent.__main__ import main as cli
from agent.tools import CLAIM_TOOLS
from backend.db import engine
from backend.tables import model_calls, settings, work_times

NO_DECISION = "I could not decide this claim."
TIMEOUT = openai.APITimeoutError(
    request=httpx2.Request("POST", harness.OPENROUTER_BASE_URL)
)
STUB_MODEL = "stub/model"
USAGE = {"prompt_tokens": 1000, "completion_tokens": 50, "cost": 0.002}


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model, after
    timing out `errors` times. At call number `stop_at` it is stopped, as Ctrl-C
    would stop it. Each reply carries its usage and model, as OpenRouter's do."""

    prompts: list[list[BaseMessage]] = Field(default_factory=list)
    errors: int = 0
    stop_at: int = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.prompts.append(messages)
        if len(self.prompts) == self.stop_at:
            raise KeyboardInterrupt
        if self.errors:
            self.errors -= 1
            raise TIMEOUT
        result = super()._generate(messages, stop, run_manager, **kwargs)
        usage = {"token_usage": USAGE, "model_name": STUB_MODEL}
        return ChatResult(generations=result.generations, llm_output=usage)


def call(name, **args):
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": f"call-{name}"}]
    )


def decide(decision, payout):
    return call(
        "record_decision",
        decision=decision,
        payout=payout,
        section="3. Trip Delay",
        reason="The reason.",
    )


def stub(*replies, errors=0):
    """A stub that gives the replies, then finishes without a decision."""
    return StubModel(
        messages=iter([*replies, AIMessage(content=NO_DECISION)]), errors=errors
    )


def stop(claim_id, run_id, *replies):
    """Work a claim with a stub that gives the replies, then is stopped at its next
    call, as Ctrl-C would stop it."""
    model = StubModel(messages=iter(replies), stop_at=len(replies) + 1)
    with pytest.raises(KeyboardInterrupt):
        claim.work_claim(claim_id, run_id, model)


def backend_claim(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()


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


def names(steps, kind="tool_call"):
    return [json.loads(s["content"])["name"] for s in steps if s["kind"] == kind]


def thread(client, claim_id) -> RunnableConfig:
    """The claim graph's config for the claim's thread."""
    thread_id = client.get(f"/api/claims/{claim_id}").json()["thread_id"]
    return {"configurable": {"thread_id": thread_id}}


def records(table: Table, claim_id: str) -> list[dict]:
    """The claim's records in one of the tables of cost and time."""
    query = select(table).where(table.c.claim_id == claim_id)
    with engine().connect() as db:
        return [dict(row) for row in db.execute(query).mappings()]


def set_limit(amount):
    with engine().begin() as db:
        db.execute(
            update(settings)
            .where(settings.c.key == "payout_approval_limit")
            .values(value=amount)
        )


@pytest.fixture
def run_id(client):
    client.post("/api/runs", json={"run_id": "run-1", "cap": 2})
    return "run-1"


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
    ]
    assert set(tool_names) <= operations


def test_the_graph_follows_the_design():
    drawn = harness.claim_graph().get_graph()
    assert set(drawn.nodes) == {
        "__start__",
        "agent",
        "tools",
        "wait_for_sign_off",
        "pay",
        "__end__",
    }
    assert {(edge.source, edge.target) for edge in drawn.edges} == {
        ("__start__", "agent"),
        ("agent", "tools"),
        ("agent", "__end__"),
        ("tools", "agent"),
        ("tools", "wait_for_sign_off"),
        ("tools", "pay"),
        ("tools", "__end__"),
        ("wait_for_sign_off", "pay"),
        ("pay", "__end__"),
    }


def test_every_graph_shares_one_in_memory_saver():
    saver = harness.claim_graph().checkpointer
    assert isinstance(saver, InMemorySaver)
    harness.claim_graph.cache_clear()
    assert harness.claim_graph().checkpointer is saver


def test_every_run_saves_each_step_before_the_next(client, run_id, monkeypatch):
    graph = harness.claim_graph()
    runs = []
    original = graph.stream

    def spy(*args, **kwargs):
        runs.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(graph, "stream", spy)
    claim.work_claim("CLM-1001", run_id, stub(decide("approve", 420.0)))
    assert [run["durability"] for run in runs] == ["sync"]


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
        decide("approve", 420.0),
    )
    assert claim.work_claim("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    assert len(model.prompts) == 7
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "decided"
    assert found["run_id"] == run_id
    assert found["payment"]["amount"] == 420.0
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [s["kind"] for s in steps] == ["tool_call", "tool_result"] * 7
    assert names(steps) == [t.name for t in CLAIM_TOOLS]
    section = json.loads(json.loads(steps[9]["content"])["content"])
    assert (section["document"], section["title"]) == ("policy_wording", "Trip Delay")
    calculation = json.loads(json.loads(steps[11]["content"])["content"])
    assert calculation["payout"] == 420.0


def test_work_claim_over_the_limit_waits_for_a_sign_off(client, run_id):
    model = stub(decide("approve", 3750.0))
    line = claim.work_claim("CLM-1003", run_id, model)
    assert line == "CLM-1003  approve  $3,750.00  waiting for sign-off"
    assert len(model.prompts) == 1
    found = client.get("/api/claims/CLM-1003").json()
    assert found["status"] == "waiting_for_sign_off"
    assert found["payment"] is None
    state = harness.claim_graph().get_state(thread(client, "CLM-1003"))
    assert state.next == ("wait_for_sign_off",)
    assert [i.value for i in state.interrupts] == [
        {"claim_id": "CLM-1003", "payout": 3750.0}
    ]


def test_the_graph_follows_the_backends_limit(client, run_id):
    set_limit(5000.0)
    line = claim.work_claim("CLM-1003", run_id, stub(decide("approve", 3750.0)))
    assert line == "CLM-1003  approve  $3,750.00"
    found = client.get("/api/claims/CLM-1003").json()
    assert found["status"] == "decided"
    assert found["payment"]["amount"] == 3750.0


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_work_claim_decline_or_refer(client, run_id, decision):
    line = claim.work_claim("CLM-1001", run_id, stub(decide(decision, 0)))
    assert line == f"CLM-1001  {decision}  $0.00"
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "decided"
    assert found["payment"] is None
    history = harness.claim_graph().get_state_history(thread(client, "CLM-1001"))
    assert all("pay" not in snapshot.next for snapshot in history)


def test_a_refused_decision_goes_back_to_the_model(client, run_id):
    model = stub(decide("approve", 0), decide("approve", 420.0))
    assert claim.work_claim("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    refusal = model.prompts[1][-1]
    assert isinstance(refusal, ToolMessage)
    assert refusal.status == "error"
    assert "payout" in json.loads(refusal.text)["detail"][0]["msg"]
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "decided"
    assert found["payment"]["amount"] == 420.0


def test_a_model_error_is_retried(client, run_id):
    model = stub(decide("approve", 420.0), errors=1)
    assert claim.work_claim("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    assert len(model.prompts) == 2
    assert client.get("/api/claims/CLM-1001").json()["status"] == "decided"


def test_retries_that_run_out_put_the_claim_back(client, run_id):
    model = stub(errors=4)
    line = claim.work_claim("CLM-1001", run_id, model)
    assert line == (
        "CLM-1001  failed: APITimeoutError: Request timed out.; back in the queue"
    )
    assert len(model.prompts) == 4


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


def test_too_many_model_calls_put_the_claim_back(client, run_id):
    looping = (call("get_claim", claim_id="CLM-1001") for _ in itertools.count())
    model = StubModel(messages=looping)
    line = claim.work_claim("CLM-1001", run_id, model)
    assert line == (
        "CLM-1001  failed: TooManyModelCalls: the claim agent made 30 model calls "
        "without a decision; back in the queue"
    )
    assert len(model.prompts) == 30
    assert client.get("/api/claims/CLM-1001").json()["status"] == "waiting"


def test_a_failed_payment_keeps_the_decision(client, run_id, monkeypatch):
    def unreachable(claim_id, amount):
        raise httpx.ConnectError("The backend is unreachable")

    monkeypatch.setattr(api, "pay_claim", unreachable)
    line = claim.work_claim("CLM-1001", run_id, stub(decide("approve", 420.0)))
    assert line == "CLM-1001  approve  $420.00  not paid"
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "in_progress"
    assert found["decision"]["payout"] == 420.0
    assert found["attempts"] == 0
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert "error" not in [s["kind"] for s in steps]


def test_a_claim_stopped_partway_carries_on(client, run_id):
    stop(
        "CLM-1001",
        run_id,
        call("get_claim", claim_id="CLM-1001"),
        call("get_policy", policy_id="POL-2001"),
    )
    stopped = backend_claim(client, "CLM-1001")
    assert stopped["status"] == "in_progress"
    model = stub(decide("approve", 420.0))
    assert claim.carry_on("CLM-1001", model) == "CLM-1001  approve  $420.00"
    found = backend_claim(client, "CLM-1001")
    assert found["thread_id"] == stopped["thread_id"]
    assert found["attempts"] == 0
    assert found["payment"]["amount"] == 420.0
    results = [m.name for m in model.prompts[0] if isinstance(m, ToolMessage)]
    assert results == ["get_claim", "get_policy"]
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert names(steps) == ["get_claim", "get_policy", "record_decision"]
    assert names(steps, "tool_result") == names(steps)


def test_a_claim_stopped_after_its_decision_is_paid_once(client, run_id, monkeypatch):
    record_decision, pay_claim, payments = api.record_decision, api.pay_claim, []

    def recorded_then_stopped(claim_id, body):
        record_decision(claim_id, body)
        raise KeyboardInterrupt

    def paying(claim_id, amount):
        payments.append(amount)
        return pay_claim(claim_id, amount)

    monkeypatch.setattr(api, "record_decision", recorded_then_stopped)
    monkeypatch.setattr(api, "pay_claim", paying)
    with pytest.raises(KeyboardInterrupt):
        claim.work_claim("CLM-1001", run_id, stub(decide("approve", 420.0)))
    assert backend_claim(client, "CLM-1001")["payment"] is None
    monkeypatch.setattr(api, "record_decision", record_decision)
    model = stub()
    assert claim.carry_on("CLM-1001", model) == "CLM-1001  approve  $420.00"
    assert model.prompts == []
    assert payments == [420.0]
    assert backend_claim(client, "CLM-1001")["status"] == "decided"


def test_a_claim_stopped_after_its_payment_pays_again_once(client, run_id, monkeypatch):
    pay_claim, payments = api.pay_claim, []

    def paid_then_stopped(claim_id, amount):
        payments.append(amount)
        found = pay_claim(claim_id, amount)
        if len(payments) == 1:
            raise KeyboardInterrupt
        return found

    monkeypatch.setattr(api, "pay_claim", paid_then_stopped)
    with pytest.raises(KeyboardInterrupt):
        claim.work_claim("CLM-1001", run_id, stub(decide("approve", 420.0)))
    paid = backend_claim(client, "CLM-1001")["payment"]
    assert claim.carry_on("CLM-1001", stub()) == "CLM-1001  approve  $420.00"
    assert payments == [420.0, 420.0]
    assert backend_claim(client, "CLM-1001")["payment"] == paid


def test_a_claim_with_nothing_saved_starts_on_its_thread(client, run_id):
    body = {"thread_id": "nothing-saved", "run_id": run_id}
    client.post("/api/claims/CLM-1001/start", json=body)
    model = stub(decide("approve", 420.0))
    assert claim.carry_on("CLM-1001", model) == "CLM-1001  approve  $420.00"
    found = backend_claim(client, "CLM-1001")
    assert found["thread_id"] == "nothing-saved"
    assert found["attempts"] == 0
    assert model.prompts[0][1].text == "Decide claim CLM-1001."
    state = harness.claim_graph().get_state(thread(client, "CLM-1001"))
    assert state.values["decision"]["payout"] == 420.0


def test_the_model_call_limit_holds_across_a_stop(client, run_id):
    reading = [call("get_claim", claim_id="CLM-1001") for _ in range(20)]
    stop("CLM-1001", run_id, *reading)
    looping = (call("get_claim", claim_id="CLM-1001") for _ in itertools.count())
    model = StubModel(messages=looping)
    assert claim.carry_on("CLM-1001", model) == (
        "CLM-1001  failed: TooManyModelCalls: the claim agent made 30 model calls "
        "without a decision; back in the queue"
    )
    assert len(model.prompts) == 10


def test_a_claim_that_fails_when_carried_on_starts_afresh(client, run_id):
    stop("CLM-1001", run_id, call("get_claim", claim_id="CLM-1001"))
    stopped = backend_claim(client, "CLM-1001")
    assert claim.carry_on("CLM-1001", stub(errors=4)) == (
        "CLM-1001  failed: APITimeoutError: Request timed out.; back in the queue"
    )
    model = stub(decide("approve", 420.0))
    assert claim.work_claim("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    found = backend_claim(client, "CLM-1001")
    assert found["thread_id"] != stopped["thread_id"]
    assert found["attempts"] == 1
    assert [m.text for m in model.prompts[0][1:]] == ["Decide claim CLM-1001."]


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
    monkeypatch.setattr(harness, "model", lambda: stub(decide("approve", 420.0)))
    cli(["CLM-1001"])
    assert capsys.readouterr().out == "CLM-1001  approve  $420.00\n"
    run = client.get("/api/runs/latest").json()
    assert run["cap"] == 1
    assert client.get("/api/claims/CLM-1001").json()["run_id"] == run["run_id"]


def test_model(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    default = harness.model()
    assert default.model_name == "openai/gpt-6-luna"
    assert default.reasoning_effort == "low"
    assert default.request_timeout == 120
    assert default.max_retries == 0
    assert harness.model_settings() == ("openai/gpt-6-luna", "low")
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    named = harness.model()
    assert named.model_name == "openrouter/free"
    assert named.reasoning_effort is None
    assert harness.model_settings() == ("openrouter/free", "none")


def test_each_model_call_and_the_stretch_are_recorded_with_the_run(client, run_id):
    model = stub(call("get_claim", claim_id="CLM-1001"), decide("approve", 420.0))
    claim.work_claim("CLM-1001", run_id, model)
    calls = records(model_calls, "CLM-1001")
    assert len(calls) == len(model.prompts) == 2
    for found in calls:
        assert found["run_id"] == run_id
        assert found["model"] == STUB_MODEL
        assert (found["prompt_tokens"], found["completion_tokens"]) == (1000, 50)
        assert found["cost"] == USAGE["cost"]
    [stretch] = records(work_times, "CLM-1001")
    assert stretch["run_id"] == run_id
    assert stretch["started_at"]
    assert 0 <= stretch["seconds"] < 5


def test_a_claim_without_a_decision_records_its_cost_and_time(client, run_id):
    model = stub(call("get_claim", claim_id="CLM-1001"))
    claim.work_claim("CLM-1001", run_id, model)
    assert client.get("/api/claims/CLM-1001").json()["status"] == "waiting"
    calls = records(model_calls, "CLM-1001")
    assert [c["run_id"] for c in calls] == [run_id, run_id]
    assert [s["run_id"] for s in records(work_times, "CLM-1001")] == [run_id]


def test_a_claim_is_one_root_run_in_its_session(client, run_id, recorder):
    claim.work_claim("CLM-1001", run_id, stub(decide("approve", 420.0)))
    thread_id = client.get("/api/claims/CLM-1001").json()["thread_id"]
    assert recorder.roots == [f"CLM-1001-{thread_id}"]


def test_no_tracing_without_langfuse_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    assert harness.tracing() == []
