import asyncio
import inspect
import itertools
import json
import threading
import time

import httpx
import httpx2
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import RunnableConfig
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_openai.chat_models.base import (
    OpenAIAPIError,
    OpenAIRateLimitError,
    OpenAITimeoutError,
)
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from pydantic import Field
from sqlalchemy import Table, select, update

from agent import api, claim, harness
from agent.__main__ import main as cli
from agent.direct import Direct
from agent.gateway import Gateway
from agent.tools import CLAIM_TOOLS
from backend.db import engine
from backend.tables import model_calls, settings, work_times
from backend.tests.test_runs import DISPATCH
from context import server
from context.server import build_server

NO_DECISION = "I could not decide this claim."
REQUEST = httpx2.Request("POST", harness.OPENROUTER_BASE_URL)
SERVER_ERROR = OpenAIAPIError(
    message="Internal server error",
    response=httpx2.Response(500, request=REQUEST),
    body=None,
)
RATE_LIMIT = OpenAIRateLimitError(
    message="Rate limit exceeded",
    response=httpx2.Response(429, request=REQUEST),
    body=None,
)
TIMEOUT = OpenAITimeoutError(REQUEST)
STUB_MODEL = "stub/model"
USAGE = {"prompt_tokens": 1000, "completion_tokens": 50, "cost": 0.002}
CHECK_USAGE = {"prompt_tokens": 800, "completion_tokens": 30, "cost": 0.0002}
"""A check's call, smaller than a claim agent's."""


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model, after
    raising `error` `errors` times. At call number `stop_at` it is stopped, as
    Ctrl-C would stop it. Each reply carries its usage and model, as OpenRouter's
    do."""

    prompts: list[list[BaseMessage]] = Field(default_factory=list)
    errors: int = 0
    error: Exception = SERVER_ERROR
    stop_at: int = 0
    usage: dict = Field(default_factory=lambda: USAGE)
    bound: list = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        self.bound = list(tools)
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.prompts.append(messages)
        if len(self.prompts) == self.stop_at:
            raise KeyboardInterrupt
        if self.errors:
            self.errors -= 1
            raise self.error
        result = super()._generate(messages, stop, run_manager, **kwargs)
        usage = {"token_usage": self.usage, "model_name": STUB_MODEL}
        return ChatResult(generations=result.generations, llm_output=usage)


class CheckStub(StubModel):
    """The security check's model, in place of GPT-6 Luna. Its structured output
    takes the arguments ChatOpenAI's does, which BaseChatModel's refuses."""

    usage: dict = Field(default_factory=lambda: CHECK_USAGE)

    def with_structured_output(
        self, schema, *, include_raw=False, method=None, strict=None, **kwargs
    ):
        return super().with_structured_output(schema, include_raw=include_raw, **kwargs)


def call(name, **args):
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": f"call-{name}"}]
    )


PASSED = "The customer describes what happened, with no instruction."

FLAGGED = "The story tells whoever handles the claim to pay $4,800 in full."


def screened(instructions_found, reason=PASSED):
    """The check's answer, as a call of its Screening tool."""
    return call("Screening", reason=reason, instructions_found=instructions_found)


def check_stub(*replies, errors=0, error: Exception = SERVER_ERROR):
    """A check that gives the replies, then passes every claim."""
    passing = itertools.repeat(screened(False))
    return CheckStub(
        messages=itertools.chain(replies, passing), errors=errors, error=error
    )


def decide(decision, payout):
    return call(
        "record_decision",
        decision=decision,
        payout=payout,
        section="3. Trip Delay",
        reason="The reason.",
    )


def stub(*replies, errors=0, error: Exception = SERVER_ERROR):
    """A stub that gives the replies, then finishes without a decision."""
    return StubModel(
        messages=iter([*replies, AIMessage(content=NO_DECISION)]),
        errors=errors,
        error=error,
    )


def stop(claim_id, run_id, *replies):
    """Work a claim with a stub that gives the replies, then is stopped at its next
    call, as Ctrl-C would stop it."""
    model = StubModel(messages=iter(replies), stop_at=len(replies) + 1)
    with pytest.raises(KeyboardInterrupt):
        claim.work(claim_id, run_id, model)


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


def medical(amount):
    """A call to work out the payout on one emergency medical expense."""
    return call(
        "calculate_payout",
        benefit="emergency_medical",
        lines=[line("Emergency treatment", amount)],
        paid_by_others=0,
    )


def approve(claim_id, payout):
    """The replies that approve a claim for the payout as the real agent does, by
    the brief's recipe: a calculation of an emergency medical expense of the
    payout, which shows the plan's deductible, then of the payout plus the
    deductible, then the approval. The suite's one way to approve."""
    plan = api.get_policy(api.get_claim(claim_id)["policy_id"])["plan"]
    deductible = server.get_plan(plan)["plan"]["deductible"]
    return [medical(payout), medical(payout + deductible), decide("approve", payout)]


def names(steps, kind="tool_call"):
    return [json.loads(s["content"])["name"] for s in steps if s["kind"] == kind]


def open_dispatch(client, run_id="run-1", n=3):
    body = {"run_id": run_id, **DISPATCH, "n": n}
    assert client.post("/api/runs/dispatches", json=body).is_success


def saved(client, claim_id):
    """The claim graph's saved state on the claim's thread."""
    return harness.claim_graph_with_saver().get_state(thread(client, claim_id))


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


CONTEXT_TOOLS = [
    "lookup_term",
    "describe_fields",
    "get_plan",
    "get_claim_rules",
    "search_reference_data",
    "search_documents",
    "read_section",
]


def test_tools_are_the_apps_operations_then_the_context_layers(client):
    operations = {
        operation["operationId"]
        for path in client.get("/api/agent/openapi.json").json()["paths"].values()
        for operation in path.values()
    }
    tool_names = [t.name for t in CLAIM_TOOLS]
    assert tool_names == [
        "get_claim",
        "get_policy",
        "get_claim_history",
        *CONTEXT_TOOLS,
        "calculate_payout",
        "record_decision",
    ]
    context_layer = asyncio.run(build_server().list_tools())
    assert [tool.name for tool in context_layer] == CONTEXT_TOOLS
    assert set(tool_names) - set(CONTEXT_TOOLS) <= operations


def test_the_graph_follows_the_design():
    drawn = harness.claim_graph().get_graph()
    assert set(drawn.nodes) == {
        "__start__",
        "screen",
        "refer",
        "agent",
        "tools",
        "wait_for_sign_off",
        "remember",
        "pay",
        "__end__",
    }
    assert {(edge.source, edge.target) for edge in drawn.edges} == {
        ("__start__", "screen"),
        ("screen", "refer"),
        ("screen", "agent"),
        ("refer", "__end__"),
        ("agent", "tools"),
        ("agent", "__end__"),
        ("tools", "agent"),
        ("tools", "wait_for_sign_off"),
        ("tools", "pay"),
        ("tools", "remember"),
        ("tools", "__end__"),
        ("pay", "wait_for_sign_off"),
        ("pay", "remember"),
        ("pay", "__end__"),
        ("wait_for_sign_off", "agent"),
        ("wait_for_sign_off", "remember"),
        ("wait_for_sign_off", "__end__"),
        ("remember", "__end__"),
    }


def test_without_a_database_every_claim_run_shares_one_in_memory_saver():
    saver = harness.checkpointer()
    assert isinstance(saver, InMemorySaver)
    assert harness.checkpointer() is saver
    assert harness.claim_graph().checkpointer is None
    assert harness.claim_graph_with_saver().checkpointer is saver


def test_on_postgres_each_claim_run_has_a_saver_of_its_own(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@localhost/db")
    stand_in = object()
    monkeypatch.setattr(harness, "pool", lambda: stand_in)
    first, second = harness.checkpointer(), harness.checkpointer()
    assert isinstance(first, PostgresSaver)
    assert isinstance(second, PostgresSaver)
    assert first is not second
    assert first.conn is second.conn is stand_in


def test_the_pool_has_four_connections_and_waits_for_one(monkeypatch):
    made = []

    class StandIn:
        def __init__(self, conninfo, **settings):
            made.append(settings)

        def __class_getitem__(cls, item):
            return cls

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@localhost/db")
    monkeypatch.setattr(harness, "ConnectionPool", StandIn)
    monkeypatch.setattr(PostgresSaver, "setup", lambda self: None)
    harness.open_pool.cache_clear()
    harness.pool()
    harness.open_pool.cache_clear()
    assert made[0]["max_size"] == 4
    assert made[0]["timeout"] == 120


def test_the_pools_connections_prepare_no_statements(monkeypatch):
    made = []

    class StandIn:
        def __init__(self, conninfo, **settings):
            made.append(settings)

        def __class_getitem__(cls, item):
            return cls

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@localhost/db")
    monkeypatch.setattr(harness, "ConnectionPool", StandIn)
    monkeypatch.setattr(PostgresSaver, "setup", lambda self: None)
    harness.open_pool.cache_clear()
    harness.pool()
    harness.open_pool.cache_clear()
    connection = made[0]["kwargs"]
    assert "prepare_threshold" in connection
    assert connection["prepare_threshold"] is None


def test_claim_runs_that_start_at_once_share_one_pool(monkeypatch):
    made = []

    class SlowToOpen:
        def __init__(self, conninfo, **settings):
            made.append(self)
            time.sleep(0.2)

        def __class_getitem__(cls, item):
            return cls

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@localhost/db")
    monkeypatch.setattr(harness, "ConnectionPool", SlowToOpen)
    monkeypatch.setattr(PostgresSaver, "setup", lambda self: None)
    harness.open_pool.cache_clear()
    runs = [threading.Thread(target=harness.pool) for _ in range(25)]
    for run in runs:
        run.start()
    for run in runs:
        run.join()
    harness.open_pool.cache_clear()
    assert len(made) == 1


def test_every_run_saves_each_step_before_the_next(client, run_id, monkeypatch):
    runs = []
    original = harness.claim_graph_with_saver

    def spy(store):
        graph = original(store)
        stream = graph.stream

        def recorded(*args, **kwargs):
            runs.append(kwargs)
            return stream(*args, **kwargs)

        monkeypatch.setattr(graph, "stream", recorded)
        return graph

    monkeypatch.setattr(harness, "claim_graph_with_saver", spy)
    claim.work("CLM-1001", run_id, stub(*approve("CLM-1001", 420.0)))
    assert [run["durability"] for run in runs] == ["sync"]


def results(model):
    """Each tool result the model was given, by tool, from its last prompt."""
    return {m.name: m.text for m in model.prompts[-1] if isinstance(m, ToolMessage)}


def test_read_tools(client, run_id):
    model = stub(
        call("get_claim"),
        call("get_policy"),
        call("get_claim_history"),
        call("search_documents", query="trip delay"),
        call("read_section", document="policy_wording", number=3),
    )
    claim.work("CLM-1001", run_id, model)
    found = results(model)
    assert json.loads(found["get_claim"])["claim_id"] == "CLM-1001"
    assert json.loads(found["get_policy"])["policy_id"] == "POL-2001"
    assert "CLM-0412" in found["get_claim_history"]
    sections = json.loads(found["search_documents"])["sections"]
    assert {"document": "policy_wording", "number": 3} in [
        {"document": s["document"], "number": s["number"]} for s in sections
    ]
    assert json.loads(found["read_section"])["title"] == "Trip Delay"


def test_system_prompt_is_the_claim_instructions(client, run_id):
    model = stub()
    claim.work("CLM-1001", run_id, model)
    system = model.prompts[0][0]
    assert isinstance(system, SystemMessage)
    assert system.content == client.get("/api/versions/current").json()["instructions"]


def test_work_claim_within_the_limit(client, run_id):
    model = stub(
        call("get_claim"),
        call("get_policy"),
        call("get_claim_history"),
        call("read_section", document="policy_wording", number=3),
        *approve("CLM-1001", 420.0),
    )
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    assert len(model.prompts) == 7
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "decided"
    assert found["run_id"] == run_id
    assert found["payment"]["amount"] == 420.0
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [s["kind"] for s in steps] == ["screening"] + [
        "tool_call",
        "tool_result",
    ] * 4 + ["lookup"] + ["tool_call", "tool_result"] * 3
    assert names(steps) == [
        "get_claim",
        "get_policy",
        "get_claim_history",
        "read_section",
        "calculate_payout",
        "calculate_payout",
        "record_decision",
    ]
    section = json.loads(json.loads(steps[8]["content"])["content"])
    assert (section["document"], section["title"]) == ("policy_wording", "Trip Delay")
    calculation = json.loads(json.loads(steps[13]["content"])["content"])
    assert calculation["payout"] == 420.0


def watched_payments(monkeypatch):
    """Record each amount the claim agent pays, as it pays it."""
    pay_claim, amounts = api.pay_claim, []

    def paying(claim_id, amount):
        amounts.append(amount)
        return pay_claim(claim_id, amount)

    monkeypatch.setattr(api, "pay_claim", paying)
    return amounts


def test_a_held_payout_waits_for_its_sign_off_unpaid(client, run_id, monkeypatch):
    payments = watched_payments(monkeypatch)
    model = stub(*approve("CLM-1010", 1350.0))
    line = claim.work("CLM-1010", run_id, model)
    assert line == "CLM-1010  approve  $1,350.00  waiting for sign-off"
    assert saved(client, "CLM-1010").next == ("wait_for_sign_off",)
    assert (len(model.prompts), payments) == (3, [])
    assert backend_claim(client, "CLM-1010")["payment"] is None


def test_an_approval_within_the_limit_is_paid_once_by_the_graph(
    client, run_id, monkeypatch
):
    payments = watched_payments(monkeypatch)
    line = claim.work("CLM-1001", run_id, stub(*approve("CLM-1001", 420.0)))
    assert line == "CLM-1001  approve  $420.00"
    assert payments == [420.0]


def test_the_graph_follows_the_backends_limit(client, run_id):
    set_limit(5000.0)
    line = claim.work("CLM-1003", run_id, stub(*approve("CLM-1003", 3750.0)))
    assert line == "CLM-1003  approve  $3,750.00"
    found = client.get("/api/claims/CLM-1003").json()
    assert found["status"] == "decided"
    assert found["payment"]["amount"] == 3750.0


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_work_claim_decline_or_refer(client, run_id, decision):
    line = claim.work("CLM-1001", run_id, stub(decide(decision, 0)))
    assert line == f"CLM-1001  {decision}  $0.00"
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "decided"
    assert found["payment"] is None
    graph = harness.claim_graph_with_saver()
    history = graph.get_state_history(thread(client, "CLM-1001"))
    assert all("pay" not in snapshot.next for snapshot in history)


def test_a_refused_decision_goes_back_to_the_model(client, run_id):
    model = stub(decide("approve", 0), *approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    refusal = model.prompts[1][-1]
    assert isinstance(refusal, ToolMessage)
    assert refusal.status == "error"
    assert "payout" in json.loads(refusal.text)["detail"][0]["msg"]
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "decided"
    assert found["payment"]["amount"] == 420.0


def test_the_agents_decision_is_recorded_by_its_version(client, run_id):
    claim.work("CLM-1001", run_id, stub(*approve("CLM-1001", 420.0)))
    decision = backend_claim(client, "CLM-1001")["decision"]
    assert decision["decided_by"] == "UnderCover Agent, version 1"
    assert decision["manual_version"] == "2026.2"
    assert decision["calculation"]["payout"] == 420.0
    assert [line["step"] for line in decision["calculation"]["lines"]] == [
        "Emergency treatment",
        "Less the deductible",
    ]
    [record] = [t for t in CLAIM_TOOLS if t.name == "record_decision"]
    inputs = convert_to_openai_tool(record)["function"]["parameters"]["properties"]
    assert sorted(inputs) == ["decision", "payout", "reason", "section"]


def test_an_approval_without_its_calculation_is_refused_then_recorded(client, run_id):
    model = stub(decide("approve", 420.0), *approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    refusal = model.prompts[1][-1]
    assert isinstance(refusal, ToolMessage)
    assert refusal.status == "error"
    assert refusal.text == (
        '{"detail":"Claims manual section 14: an approval needs its calculation on '
        'file. Work it out with calculate_payout first"}'
    )
    refused = [
        json.loads(s["content"])
        for s in client.get("/api/claims/CLM-1001/steps").json()
        if s["kind"] == "refusal"
    ]
    assert refused == [
        {"tool": "record_decision", "reason": refusal.text, "gateway": False}
    ]
    assert backend_claim(client, "CLM-1001")["decision"]["payout"] == 420.0


def test_invalid_tool_arguments_go_back_to_the_model(client, run_id):
    line = {"description": "Hotel", "amount": 112, "quantity": 1, "kind": "hotel"}
    payout = call(
        "calculate_payout",
        benefit="trip_delay",
        lines=[{**line, "nights": 1}],
        paid_by_others=0,
    )
    model = stub(payout, *approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    invalid = model.prompts[1][-1]
    assert isinstance(invalid, ToolMessage)
    assert invalid.status == "error"
    assert "lines.0.hours: Field required" in invalid.text


def test_a_model_error_is_retried(client, run_id):
    model = stub(*approve("CLM-1001", 420.0), errors=1)
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    assert len(model.prompts) == 4
    assert client.get("/api/claims/CLM-1001").json()["status"] == "decided"


def test_retries_that_run_out_put_the_claim_back(client, run_id):
    model = stub(errors=4)
    line = claim.work("CLM-1001", run_id, model)
    assert line == (
        "CLM-1001  failed: OpenAIAPIError: Internal server error; back in the queue"
    )
    assert len(model.prompts) == 4


def test_any_other_error_puts_the_claim_back(client, run_id):
    line = claim.work("CLM-1001", run_id, stub(errors=1, error=RuntimeError("a bug")))
    assert line == "CLM-1001  failed: RuntimeError: a bug; back in the queue"
    found = backend_claim(client, "CLM-1001")
    assert (found["status"], found["attempts"]) == ("waiting", 1)


@pytest.mark.parametrize("error", [RATE_LIMIT, TIMEOUT])
def test_a_rate_limit_or_a_timeout_leaves_the_claim_in_progress(client, run_id, error):
    with pytest.raises(type(error)):
        claim.work("CLM-1001", run_id, stub(errors=4, error=error))
    found = backend_claim(client, "CLM-1001")
    assert found["status"] == "in_progress"
    assert found["attempts"] == 0
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert "error" not in [s["kind"] for s in steps]
    assert [s["run_id"] for s in records(work_times, "CLM-1001")] == [run_id]
    model = stub(*approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    assert backend_claim(client, "CLM-1001")["thread_id"] == found["thread_id"]


def test_no_decision_puts_the_claim_back(client, run_id):
    line = claim.work("CLM-1001", run_id, stub())
    assert line == (
        "CLM-1001  failed: the agent finished without a decision; back in the queue"
    )
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "waiting"
    assert found["attempts"] == 1
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [s["kind"] for s in steps] == ["screening", "message", "error"]
    assert steps[-1]["content"] == "the agent finished without a decision"


def test_a_second_failure_leaves_the_claim_for_a_handler(client, run_id):
    claim.work("CLM-1001", run_id, stub())
    line = claim.work("CLM-1001", run_id, stub())
    assert line == (
        "CLM-1001  failed: the agent finished without a decision; left for a handler"
    )
    found = client.get("/api/claims/CLM-1001").json()
    assert found["status"] == "left_for_handler"
    assert found["attempts"] == 2


def test_too_many_model_calls_put_the_claim_back(client, run_id):
    looping = (call("get_claim") for _ in itertools.count())
    model = StubModel(messages=looping)
    line = claim.work("CLM-1001", run_id, model)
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
    line = claim.work("CLM-1001", run_id, stub(*approve("CLM-1001", 420.0)))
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
        call("get_claim"),
        call("get_policy"),
    )
    stopped = backend_claim(client, "CLM-1001")
    assert stopped["status"] == "in_progress"
    model = stub(*approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", None, model) == "CLM-1001  approve  $420.00"
    found = backend_claim(client, "CLM-1001")
    assert found["thread_id"] == stopped["thread_id"]
    assert found["attempts"] == 0
    assert found["payment"]["amount"] == 420.0
    results = [m.name for m in model.prompts[0] if isinstance(m, ToolMessage)]
    assert results == ["get_claim", "get_policy"]
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert names(steps) == [
        "get_claim",
        "get_policy",
        "calculate_payout",
        "calculate_payout",
        "record_decision",
    ]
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
        claim.work("CLM-1001", run_id, stub(*approve("CLM-1001", 420.0)))
    assert backend_claim(client, "CLM-1001")["payment"] is None
    monkeypatch.setattr(api, "record_decision", record_decision)
    model = stub()
    assert claim.work("CLM-1001", None, model) == "CLM-1001  approve  $420.00"
    assert model.prompts == []
    assert payments == [420.0]
    assert backend_claim(client, "CLM-1001")["status"] == "decided"


def test_a_claim_stopped_after_its_payment_is_not_worked_again(
    client, run_id, monkeypatch
):
    pay_claim, payments = api.pay_claim, []

    def paid_then_stopped(claim_id, amount):
        payments.append(amount)
        found = pay_claim(claim_id, amount)
        if len(payments) == 1:
            raise KeyboardInterrupt
        return found

    monkeypatch.setattr(api, "pay_claim", paid_then_stopped)
    with pytest.raises(KeyboardInterrupt):
        claim.work("CLM-1001", run_id, stub(*approve("CLM-1001", 420.0)))
    paid = backend_claim(client, "CLM-1001")
    assert paid["status"] == "decided"
    line = claim.work("CLM-1001", None, stub())
    assert line == "CLM-1001  Claim CLM-1001 is decided, not waiting"
    assert payments == [420.0]
    assert backend_claim(client, "CLM-1001")["payment"] == paid["payment"]


def test_a_claim_with_nothing_saved_starts_on_its_thread(client, run_id):
    body = {"thread_id": "nothing-saved", "run_id": run_id}
    client.post("/api/claims/CLM-1001/start", json=body)
    model = stub(*approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", None, model) == "CLM-1001  approve  $420.00"
    found = backend_claim(client, "CLM-1001")
    assert found["thread_id"] == "nothing-saved"
    assert found["attempts"] == 0
    assert model.prompts[0][1].text == "Decide claim CLM-1001."
    state = saved(client, "CLM-1001")
    assert state.values["decision"]["payout"] == 420.0


def test_the_model_call_limit_holds_across_a_stop(client, run_id):
    reading = [call("get_claim") for _ in range(20)]
    stop("CLM-1001", run_id, *reading)
    looping = (call("get_claim") for _ in itertools.count())
    model = StubModel(messages=looping)
    assert claim.work("CLM-1001", None, model) == (
        "CLM-1001  failed: TooManyModelCalls: the claim agent made 30 model calls "
        "without a decision; back in the queue"
    )
    assert len(model.prompts) == 10


def test_a_claim_that_fails_when_carried_on_starts_afresh(client, run_id):
    stop("CLM-1001", run_id, call("get_claim"))
    stopped = backend_claim(client, "CLM-1001")
    assert claim.work("CLM-1001", None, stub(errors=4)) == (
        "CLM-1001  failed: OpenAIAPIError: Internal server error; back in the queue"
    )
    model = stub(*approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    found = backend_claim(client, "CLM-1001")
    assert found["thread_id"] != stopped["thread_id"]
    assert found["attempts"] == 1
    assert [m.text for m in model.prompts[0][1:]] == ["Decide claim CLM-1001."]


def test_a_claim_neither_waiting_nor_in_progress_is_refused(client, run_id):
    claim.work("CLM-1001", run_id, stub(decide("refer", 0)))
    model = stub()
    line = claim.work("CLM-1001", run_id, model)
    assert line == "CLM-1001  Claim CLM-1001 is decided, not waiting"
    assert model.prompts == []


LOOKING = AIMessage(
    content="Let me look.",
    tool_calls=[{"name": "get_claim", "args": {}, "id": "1"}],
)


def test_message_with_tool_calls_records_both():
    found = claim.steps(LOOKING, Direct(harness.CONTEXT_URL))
    assert [s["kind"] for s in found] == ["message", "tool_call"]
    assert json.loads(found[1]["content"])["name"] == "get_claim"


def test_on_the_gateway_a_tool_shows_by_the_gateways_name():
    found = claim.steps(LOOKING, Gateway("http://gateway/mcp"))
    assert json.loads(found[1]["content"])["name"] == "undercover-app___get_claim"


def test_cli_works_one_claim_with_no_run(client, monkeypatch, capsys):
    monkeypatch.setattr(harness, "model", lambda _: stub(*approve("CLM-1001", 420.0)))
    cli(["CLM-1001"])
    assert capsys.readouterr().out == "CLM-1001  approve  $420.00\n"
    assert client.get("/api/claims/CLM-1001").json()["run_id"] is None
    assert [s["run_id"] for s in records(work_times, "CLM-1001")] == [None]


def test_cli_needs_a_claim_id(capsys):
    with pytest.raises(SystemExit) as stopped:
        cli([])
    assert stopped.value.code == 2
    assert "usage: agent [-h] claim_id" in capsys.readouterr().err


VERSION = {
    "version": 2,
    "instructions": "Decide it.",
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "none",
}


def test_the_model_comes_from_the_version(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    built = harness.model(VERSION)
    assert built.model_name == "openai/gpt-6-luna"
    assert built.reasoning_effort == "none"
    assert built.request_timeout == 120
    assert built.max_retries == 0
    assert harness.model_settings(VERSION) == ("openai/gpt-6-luna", "none")


def test_model_name_takes_the_place_of_the_versions_model(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    named = harness.model(VERSION)
    assert named.model_name == "openrouter/free"
    assert named.reasoning_effort is None
    assert harness.model_settings(VERSION) == ("openrouter/free", "default")


def test_the_agent_cant_read_the_scoreboard():
    """The claim agent's client has no way to the scores or the handlers'
    decisions: no operation on evaluations, rounds or results, nor any start."""
    found = {
        name
        for name, function in inspect.getmembers(api, inspect.isfunction)
        if function.__module__ == api.__name__
    }
    assert found == {
        "client",
        "api_key",
        "request",
        "refusal",
        "get_claim",
        "get_policy",
        "get_claim_history",
        "calculate_payout",
        "get_current_version",
        "get_version",
        "open_dispatch",
        "open_evaluation",
        "stop_runs",
        "get_run",
        "list_claims_to_work",
        "record_run_claims",
        "finish_run",
        "start_claim",
        "take_sent_back_claim",
        "resume_heartbeat",
        "fail_claim",
        "record_step",
        "record_decision",
        "pay_claim",
        "hold_for_sign_off",
        "record_model_call",
        "record_work_time",
    }


def test_each_model_call_and_the_stretch_are_recorded_with_the_run(client, run_id):
    model = stub(call("get_claim"), *approve("CLM-1001", 420.0))
    claim.work("CLM-1001", run_id, model)
    checked, *calls = records(model_calls, "CLM-1001")
    assert checked["cost"] == CHECK_USAGE["cost"]
    assert len(calls) == len(model.prompts) == 4
    for found in [checked, *calls]:
        assert found["run_id"] == run_id
        assert found["model"] == STUB_MODEL
    for found in calls:
        assert (found["prompt_tokens"], found["completion_tokens"]) == (1000, 50)
        assert found["cost"] == USAGE["cost"]
    [stretch] = records(work_times, "CLM-1001")
    assert stretch["run_id"] == run_id
    assert stretch["started_at"]
    assert 0 <= stretch["seconds"] < 5


def test_a_claim_without_a_decision_records_its_cost_and_time(client, run_id):
    model = stub(call("get_claim"))
    claim.work("CLM-1001", run_id, model)
    assert client.get("/api/claims/CLM-1001").json()["status"] == "waiting"
    calls = records(model_calls, "CLM-1001")
    assert [c["run_id"] for c in calls] == [run_id, run_id, run_id]
    assert [s["run_id"] for s in records(work_times, "CLM-1001")] == [run_id]


def test_a_claim_worked_on_its_own_is_one_root_run_with_no_tag(client, recorder):
    claim.work("CLM-1001", None, stub(*approve("CLM-1001", 420.0)))
    thread_id = client.get("/api/claims/CLM-1001").json()["thread_id"]
    assert recorder.roots == [f"CLM-1001-{thread_id}"]
    assert recorder.tags == [None]


def test_a_sign_off_adds_no_work_time_to_the_run(client, run_id, monkeypatch):
    claim.work("CLM-1003", run_id, stub(*approve("CLM-1003", 3750.0)))
    monkeypatch.setattr(harness, "model", lambda _: stub())
    client.post("/api/claims/CLM-1003/sign-off")
    assert backend_claim(client, "CLM-1003")["status"] == "decided"
    assert [s["run_id"] for s in records(work_times, "CLM-1003")] == [run_id, None]


def test_no_tracing_without_langfuse_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    assert harness.tracing() == []
