"""The two routes to the claim agent's tools: the direct route and the Gateway, here
the stand-in Gateway in the test process."""

import asyncio
import json

import pytest
from langchain_core.messages import ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_mcp_adapters.client import MultiServerMCPClient

from agent import api, claim, gateway, harness, mcp_client
from agent.direct import Direct
from agent.gateway import Gateway
from agent.tests.conftest import GATEWAY_URL, STAND_IN_KEY
from agent.tests.test_claim import (
    approve,
    backend_claim,
    call,
    decide,
    open_dispatch,
    results,
    set_limit,
    stub,
)
from context import server

VERSION = {
    "version": 1,
    "instructions": "Decide it.",
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "low",
}

NO_ID = ["get_claim", "get_policy", "get_claim_history", "calculate_payout"]


@pytest.fixture
def run_id(client):
    open_dispatch(client)
    return "run-1"


def offered(model):
    """The tools the model was offered, as the model sees them."""
    return [convert_to_openai_tool(tool)["function"] for tool in model.bound]


def test_the_model_is_offered_the_same_tools_on_each_route(
    client, run_id, stand_in_gateway, monkeypatch
):
    direct = stub()
    claim.work("CLM-1001", run_id, direct)
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", GATEWAY_URL)
    on_gateway = stub()
    claim.work("CLM-1002", run_id, on_gateway)
    assert offered(direct) == offered(on_gateway)
    for tool in offered(direct):
        if tool["name"] in NO_ID:
            assert not [
                p for p in tool["parameters"]["properties"] if p.endswith("_id")
            ]


def steps_of(client, claim_id, kind):
    steps = client.get(f"/api/claims/{claim_id}/steps").json()
    return [json.loads(s["content"]) for s in steps if s["kind"] == kind]


def watched_requests(monkeypatch):
    """Keep each request the agent sends straight to the app, as method and path."""
    request, sent = api.request, []

    def watching(method, path, body=None):
        sent.append((method, path))
        return request(method, path, body)

    monkeypatch.setattr(api, "request", watching)
    return sent


def test_on_the_gateway_the_tools_and_the_payment_go_through_it(
    client, run_id, on_gateway, monkeypatch
):
    model = stub(
        call("get_claim"),
        call("get_policy"),
        call("get_claim_history"),
        call("read_section", document="policy_wording", number=3),
        *approve("CLM-1001", 420.0),
    )
    sent = watched_requests(monkeypatch)
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    assert on_gateway.calls == [
        "undercover-app___get_claim",
        "undercover-app___get_policy",
        "undercover-app___get_claim_history",
        "undercover-context___read_section",
        "undercover-app___calculate_payout",
        "undercover-app___calculate_payout",
        "undercover-app___record_decision",
        "undercover-app___pay_claim",
    ]
    assert on_gateway.signed_with == {(STAND_IN_KEY, "us-east-1")}
    assert backend_claim(client, "CLM-1001")["payment"]["amount"] == 420.0
    paths = {f"{method} {path}" for method, path in sent}
    assert {
        "GET /claims/CLM-1001",
        "POST /claims/CLM-1001/start",
        "POST /claims/CLM-1001/steps",
        "POST /claims/CLM-1001/model-calls",
        "POST /claims/CLM-1001/work-times",
    } <= paths
    for operation in ["decision", "payment", "policies", "customers", "documents"]:
        assert not [path for path in paths if operation in path]
    shown = [step["name"] for step in steps_of(client, "CLM-1001", "tool_call")]
    assert shown == on_gateway.calls[:-1]


def test_a_refusal_by_the_app_reaches_the_model_on_each_route(client, route, run_id):
    model = stub(decide("approve", 0), *approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    refused = model.prompts[1][-1]
    assert isinstance(refused, ToolMessage)
    assert refused.status == "error"
    assert "Claims manual section 14: an approval needs a payout above zero" in (
        refused.text
    )
    [refusal] = steps_of(client, "CLM-1001", "refusal")
    name = (
        "record_decision" if route == "direct" else "undercover-app___record_decision"
    )
    assert refusal == {"tool": name, "reason": refused.text, "gateway": False}
    assert "tool_result" in [
        s["kind"] for s in client.get("/api/claims/CLM-1001/steps").json()
    ]


def test_a_tool_that_fails_otherwise_fails_the_claim_with_its_cause(
    client, route, run_id, monkeypatch
):
    def down(url, auth, name, args):
        raise ConnectionError("the context layer is down")

    monkeypatch.setattr(mcp_client, "call", down)
    model = stub(call("get_claim_rules"))
    assert claim.work("CLM-1001", run_id, model) == (
        "CLM-1001  failed: ConnectionError: the context layer is down; "
        "back in the queue"
    )


def test_a_tool_the_gateway_refuses_is_a_refusal_and_the_work_goes_on(
    client, run_id, on_gateway
):
    on_gateway.deny = {"undercover-app___get_policy"}
    model = stub(call("get_policy"), *approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    refused = model.prompts[1][-1]
    assert isinstance(refused, ToolMessage)
    assert refused.status == "error"
    assert refused.text.startswith(
        "The Gateway refused the call: Tool Execution Denied"
    )
    [refusal] = steps_of(client, "CLM-1001", "refusal")
    assert refusal == {
        "tool": "undercover-app___get_policy",
        "reason": refused.text,
        "gateway": True,
    }


def test_a_payment_the_gateway_refuses_waits_for_a_sign_off(
    client, run_id, on_gateway, monkeypatch
):
    set_limit(2000.0)
    model = stub(*approve("CLM-1001", 1500.0))
    line = claim.work("CLM-1001", run_id, model)
    assert line == "CLM-1001  approve  $1,500.00  waiting for sign-off"
    [refusal] = steps_of(client, "CLM-1001", "refusal")
    assert refusal["tool"] == "undercover-app___pay_claim"
    assert refusal["gateway"] is True
    assert refusal["reason"].startswith("Tool Execution Denied")
    held = backend_claim(client, "CLM-1001")
    assert (held["status"], held["payment"]) == ("waiting_for_sign_off", None)
    assert harness.paused(held)
    monkeypatch.setattr(harness, "model", lambda _: stub())
    client.post("/api/claims/CLM-1001/sign-off")
    paid = backend_claim(client, "CLM-1001")
    assert paid["status"] == "decided"
    assert paid["payment"]["amount"] == 1500.0
    assert paid["payment"]["signed_off_by"] == "Dana Whitfield"
    assert not harness.paused(paid)


CLAIM = {
    "claim_id": "CLM-1001",
    "policy_id": "POL-2001",
    "customer_id": "CUS-3001",
    "copy_of": None,
}


def route_of_next_run():
    return claim.context(CLAIM, None, stub(), VERSION, None).route


def test_the_route_is_read_as_each_claim_run_is_built(monkeypatch):
    assert route_of_next_run() == Direct("http://127.0.0.1:8006/mcp")
    monkeypatch.setenv("UNDERCOVER_CONTEXT", "http://context.example/mcp")
    assert route_of_next_run() == Direct("http://context.example/mcp")
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", GATEWAY_URL)
    assert route_of_next_run() == Gateway(GATEWAY_URL)


def test_the_apps_address_is_read_as_each_request_is_sent(monkeypatch):
    assert api.client().base_url == "http://localhost:8000"
    monkeypatch.setenv("UNDERCOVER_API", "https://app.example")
    assert api.client().base_url == "https://app.example"


def test_a_call_leaves_the_threads_event_loop_as_it_was(on_gateway):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        answer = mcp_client.call(
            GATEWAY_URL,
            gateway.signing(),
            "undercover-app___get_claim",
            {"claim_id": "CLM-1001"},
        )
        assert asyncio.get_event_loop() is loop
        assert not loop.is_closed()
    finally:
        asyncio.set_event_loop(None)
        loop.close()
    assert json.loads(answer)["claim_id"] == "CLM-1001"


def test_the_tools_are_listed_once_per_server(on_gateway, monkeypatch):
    get_tools, listed = MultiServerMCPClient.get_tools, []

    async def listing(self, **kwargs):
        listed.append(self.connections["server"]["url"])
        return await get_tools(self, **kwargs)

    monkeypatch.setattr(MultiServerMCPClient, "get_tools", listing)
    route = Gateway(GATEWAY_URL)
    route.get_claim("CLM-1001")
    route.get_policy("POL-2001")
    assert listed == [GATEWAY_URL]


LOOKUPS = [
    ("lookup_term", {"term": "unattended"}, 'the term "unattended"'),
    ("describe_fields", {"record": "previous_claim"}, "the fields of a previous claim"),
    ("get_plan", {"plan": "premium"}, "the premium plan"),
    ("get_claim_rules", {}, "the claim rules"),
    (
        "search_reference_data",
        {"query": "lisbon strike"},
        'a search for "lisbon strike"',
    ),
    ("search_documents", {"query": "deductible"}, 'a search for "deductible"'),
    (
        "read_section",
        {"document": "claims_manual", "number": 14},
        "section 14 of the claims manual",
    ),
]


def test_the_context_layers_tools_answer_and_each_is_a_lookup(client, route, run_id):
    calls = [call(tool, **args) for tool, args, _ in LOOKUPS]
    model = stub(*calls, *approve("CLM-1001", 420.0))
    assert claim.work("CLM-1001", run_id, model) == "CLM-1001  approve  $420.00"
    answers = results(model)
    for tool, args, _ in LOOKUPS:
        assert json.loads(answers[tool]) == getattr(server, tool)(**args)
    lookups = steps_of(client, "CLM-1001", "lookup")
    assert [(found["tool"], found["what"]) for found in lookups] == [
        (tool, what) for tool, _, what in LOOKUPS
    ]
    files = [[source["file"] for source in found["sources"]] for found in lookups]
    assert files == [
        ["glossary.yaml"],
        ["data_dictionary.yaml"],
        ["plans.yaml"],
        ["claim_rules.yaml"],
        ["reference_data.yaml"],
        ["policy_wording.md", "claims_manual.md"],
        ["claims_manual.md"],
    ]
    for found in lookups:
        for source in found["sources"]:
            assert set(source) == {"file", "system", "owner", "reviewed"}


def test_on_the_gateway_the_context_layers_tools_go_through_it(
    client, run_id, on_gateway
):
    calls = [call(tool, **args) for tool, args, _ in LOOKUPS]
    claim.work("CLM-1001", run_id, stub(*calls, *approve("CLM-1001", 420.0)))
    gateway_names = [f"undercover-context___{tool}" for tool, _, _ in LOOKUPS]
    assert on_gateway.calls[: len(LOOKUPS)] == gateway_names
    shown = [step["name"] for step in steps_of(client, "CLM-1001", "tool_call")]
    assert shown[: len(LOOKUPS)] == gateway_names


def test_a_section_the_context_layer_refuses_reaches_the_model(client, route, run_id):
    model = stub(
        call("read_section", document="claims_manual", number=99),
        *approve("CLM-1001", 420.0),
    )
    claim.work("CLM-1001", run_id, model)
    refused = model.prompts[1][-1]
    assert isinstance(refused, ToolMessage)
    assert refused.status == "error"
    assert "Section 99 of claims_manual not found" in refused.text
    [refusal] = steps_of(client, "CLM-1001", "refusal")
    assert refusal["gateway"] is False
    assert steps_of(client, "CLM-1001", "lookup") == []
