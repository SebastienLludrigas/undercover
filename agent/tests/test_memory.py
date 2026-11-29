import json

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent import api, claim, harness
from agent.__main__ import main as cli
from agent.tests.conftest import MEMORY_ID
from agent.tests.test_claim import (
    FLAGGED,
    approve,
    backend_claim,
    call,
    check_stub,
    decide,
    open_dispatch,
    screened,
    stub,
)

UNREACHABLE = EndpointConnectionError(
    endpoint_url="https://bedrock-agentcore.us-east-1.amazonaws.com"
)
DENIED = ClientError(
    {"Error": {"Code": "AccessDeniedException", "Message": "Not allowed"}},
    "RetrieveMemoryRecords",
)

MEMORIES = [
    ("/customers/CUS-3001/facts/", "Flies with Alitalia to Rome often."),
    ("/customers/CUS-3001/claims/CLM-0999/", "A delayed flight in 2025, paid."),
    ("/customers/CUS-3001/claims/CLM-1001/", "This claim's own summary."),
    ("/customers/CUS-3002/facts/", "Another customer's fact."),
]
"""What AgentCore keeps of CLM-1001's customer, CUS-3001, and of another."""


@pytest.fixture
def run_id(client):
    open_dispatch(client)
    return "run-1"


def steps(client, claim_id, kind):
    found = client.get(f"/api/claims/{claim_id}/steps").json()
    return [json.loads(s["content"]) for s in found if s["kind"] == kind]


def offered(model):
    return [tool.name for tool in model.bound]


def test_memory_is_on_with_its_id_and_never_for_an_evaluations_copy(
    memory, monkeypatch
):
    assert harness.memory_store({"copy_of": None}) is memory
    assert memory.built == [{"memory_id": MEMORY_ID, "region_name": "us-east-1"}]
    assert harness.memory_store({"copy_of": "CLM-1021"}) is None
    monkeypatch.delenv("UNDERCOVER_MEMORY_ID")
    assert harness.memory_store({"copy_of": None}) is None


def test_after_the_agents_decision_the_claim_and_decision_are_saved(
    client, run_id, memory
):
    model = stub(*approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    assert "search_memory" in offered(model)
    [(actor, session, told), (*same, decided)] = memory.events
    assert (actor, session) == tuple(same) == ("CUS-3001", "CLM-1001")
    assert isinstance(told, HumanMessage)
    assert isinstance(decided, AIMessage)
    found = backend_claim(client, "CLM-1001")
    assert json.loads(told.text) == {
        "summary": found["summary"],
        "claim_type": "trip_delay",
        "incident_date": "2026-06-18",
        "incident_location": "Rome, Italy",
        "items": found["items"],
    }
    assert json.loads(decided.text) == {
        "decision": "approve",
        "payout": 420.0,
        "section": "3. Trip Delay",
        "reason": "The reason.",
    }
    saved = {"claim": json.loads(told.text), "decision": json.loads(decided.text)}
    assert steps(client, "CLM-1001", "memory_save") == [saved]
    kinds = [s["kind"] for s in client.get("/api/claims/CLM-1001/steps").json()]
    assert kinds[-1] == "memory_save"
    assert found["payment"]["amount"] == 420.0


def test_nothing_is_saved_for_a_claim_the_check_referred(
    client, run_id, memory, monkeypatch
):
    flagged = check_stub(screened(True, FLAGGED))
    monkeypatch.setattr(harness, "check_model", lambda: flagged)
    assert claim.work("CLM-1901", run_id, stub()) == "CLM-1901  refer  $0.00"
    assert memory.events == []
    assert steps(client, "CLM-1901", "memory_save") == []


def test_a_claim_stopped_before_its_payment_is_saved_once_paid(
    client, run_id, memory, monkeypatch
):
    pay_claim = api.pay_claim

    def stopped(claim_id, amount):
        raise KeyboardInterrupt

    monkeypatch.setattr(api, "pay_claim", stopped)
    with pytest.raises(KeyboardInterrupt):
        claim.work("CLM-1001", run_id, stub(*approve("CLM-1001", 420.0)))
    assert memory.events == []
    monkeypatch.setattr(api, "pay_claim", pay_claim)
    model = stub()
    assert claim.work("CLM-1001", None, model) == "CLM-1001  approve  $420.00"
    assert model.prompts == []
    assert len(memory.events) == 2
    assert len(steps(client, "CLM-1001", "memory_save")) == 1
    assert backend_claim(client, "CLM-1001")["payment"]["amount"] == 420.0


def test_a_claim_stopped_while_it_was_saved_is_already_paid(
    client, run_id, memory, monkeypatch
):
    def stopped(ops):
        raise KeyboardInterrupt

    monkeypatch.setattr(memory, "batch", stopped)
    with pytest.raises(KeyboardInterrupt):
        claim.work("CLM-1001", run_id, stub(*approve("CLM-1001", 420.0)))
    found = backend_claim(client, "CLM-1001")
    assert (found["status"], found["payment"]["amount"]) == ("decided", 420.0)
    assert claim.work("CLM-1001", None, stub()) == (
        "CLM-1001  Claim CLM-1001 is decided, not waiting"
    )
    assert steps(client, "CLM-1001", "memory_save") == []


def test_search_memory_finds_this_customers_earlier_claims_only(client, run_id, memory):
    memory.memories = MEMORIES
    model = stub(call("search_memory", query="earlier delays"), decide("decline", 0))
    claim.work("CLM-1001", run_id, model)
    assert memory.searches == [(("customers", "CUS-3001"), "earlier delays", 5)]
    found = ["Flies with Alitalia to Rome often.", "A delayed flight in 2025, paid."]
    [result] = [m for m in model.prompts[1] if isinstance(m, ToolMessage)]
    assert json.loads(result.text) == found
    searched = {"query": "earlier delays", "found": found}
    assert steps(client, "CLM-1001", "memory_search") == [searched]


def test_without_a_memory_id_there_is_no_memory(client, run_id, monkeypatch):
    built = []
    monkeypatch.setattr(harness, "AgentCoreMemoryStore", built.append)
    model = stub(*approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    assert "search_memory" not in offered(model)
    assert built == []
    assert steps(client, "CLM-1001", "memory_save") == []


def test_a_model_that_searches_without_memory_is_refused(client, run_id):
    model = stub(call("search_memory", query="earlier claims"), decide("decline", 0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  decline  $0.00"
    [refusal] = [m for m in model.prompts[1] if isinstance(m, ToolMessage)]
    assert refusal.status == "error"
    assert refusal.text == "There is no memory to search on this claim."
    reason = {"tool": "search_memory", "reason": refusal.text, "gateway": False}
    assert steps(client, "CLM-1001", "refusal") == [reason]


@pytest.mark.parametrize("error", [UNREACHABLE, DENIED], ids=["unreachable", "denied"])
def test_a_save_that_fails_leaves_a_warning_and_the_claim_paid(
    client, run_id, memory, error, caplog
):
    memory.error = error
    model = stub(*approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    assert f"CLM-1001 wasn't saved to memory: {error}" in caplog.text
    assert backend_claim(client, "CLM-1001")["payment"]["amount"] == 420.0
    assert steps(client, "CLM-1001", "memory_save") == []


@pytest.mark.parametrize("error", [UNREACHABLE, DENIED], ids=["unreachable", "denied"])
def test_a_search_that_fails_reaches_the_model_as_a_refusal(
    client, run_id, memory, error
):
    memory.error = error
    model = stub(call("search_memory", query="earlier claims"), decide("decline", 0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  decline  $0.00"
    [refusal] = [m for m in model.prompts[1] if isinstance(m, ToolMessage)]
    assert refusal.status == "error"
    assert refusal.text == f"Memory couldn't be searched: {error}"
    reason = {"tool": "search_memory", "reason": refusal.text, "gateway": False}
    assert steps(client, "CLM-1001", "refusal") == [reason]


def test_the_command_line_remembers_the_claim(client, memory, monkeypatch, capsys):
    monkeypatch.setattr(harness, "model", lambda _: stub(decide("decline", 0)))
    cli(["CLM-1001"])
    assert capsys.readouterr().out == "CLM-1001  decline  $0.00\n"
    assert [session for _, session, _ in memory.events] == ["CLM-1001"] * 2
