import inspect
import itertools
import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatResult
from pydantic import Field
from sqlalchemy import func, select

from agent import api, harness, improver_api, service
from agent.improver import INSTRUCTIONS
from agent.tests.test_claim import STUB_MODEL, USAGE
from agent.tests.test_dispatcher import SIX, ClaimStub, only_waiting
from agent.tests.test_service import HeldStub
from agent.tools import CLAIM_TOOLS, search_memory
from backend.db import engine
from backend.tables import improver_calls

LUNA = "openai/gpt-6-luna"
CHANGE = {
    "instructions": "Decide the claim.\nCheck the dates.",
    "model": LUNA,
    "reasoning_effort": "low",
    "reason": "Most misses were claims filed too late.",
}
RECIPE = {
    "recipe": "1. Call read_results.\n2. Think harder.",
    "reason": "The first rule fixed one claim only.",
}
DONE = AIMessage(content="This round is done.")

ids = itertools.count()


def act(name, **args):
    """The improver's reply calling one tool."""
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": f"call-{next(ids)}"}]
    )


class ImproverStub(GenericFakeChatModel):
    """The improver's stub: it gives scripted replies, each with its usage, and
    keeps each prompt and the settings it was bound with."""

    prompts: list[list[BaseMessage]] = Field(default_factory=list)
    bound: list[dict] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        self.bound.append(kwargs)
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.prompts.append(messages)
        result = super()._generate(messages, stop, run_manager, **kwargs)
        usage = {"token_usage": USAGE, "model_name": STUB_MODEL}
        return ChatResult(generations=result.generations, llm_output=usage)


@pytest.fixture(autouse=True)
def no_run_going(monkeypatch):
    """Give each test a service with no run going."""
    monkeypatch.setattr(service, "running", service.OneRun())


@pytest.fixture
def improver(client, monkeypatch):
    """Claim agents that refer each claim, and an improver that gives the replies
    passed to it, then says it is done."""
    monkeypatch.setattr(harness, "model", lambda _: ClaimStub())
    monkeypatch.delenv("MODEL_NAME", raising=False)

    def scripted(*replies):
        stub = ImproverStub(messages=iter([*replies, DONE]))
        monkeypatch.setattr(harness, "improver_model", lambda: stub)
        return stub

    return scripted


def start_round():
    return TestClient(service.app).post(
        "/rounds", json={"started_by": "Dana Whitfield"}
    )


def latest_round(client):
    return client.get("/api/rounds").json()[0]


def decide(client, decision="approve", reason=""):
    """A handler's decision on the latest round's waiting proposal, through the
    backend."""
    found = latest_round(client)
    [waiting] = [p for p in found["proposals"] if p["status"] == "waiting"]
    path = f"/api/rounds/{found['round_id']}/proposals/{waiting['proposal_id']}"
    body = {"decision": decision, "reason": reason}
    return client.post(f"{path}/decision", json=body)


def round_runs(client, round_id):
    found = client.get("/api/evaluations").json()
    return [run for run in found if run["round_id"] == round_id]


def last_message(stub):
    return stub.prompts[-1][-1].content


def test_the_improver_knows_each_of_the_claim_agents_tools():
    for tool in [*CLAIM_TOOLS, search_memory]:
        assert f"`{tool.name}`" in INSTRUCTIONS


def test_a_round_runs_the_first_evaluations_then_pauses_on_a_proposal(client, improver):
    stub = improver(act("read_results"), act("propose_change", **CHANGE))
    started = start_round()
    assert started.status_code == 202
    round_id = started.json()["round_id"]
    runs = round_runs(client, round_id)
    assert sorted(run["eval_set"] for run in runs) == [
        "evaluation",
        "held_out",
        "held_out",
    ]
    assert {(run["status"], run["version"]) for run in runs} == {("finished", 1)}
    results = json.loads(stub.prompts[1][-1].content)
    assert results["current_version"]["version"] == 1
    found = latest_round(client)
    assert (found["round_id"], found["stage"]) == (round_id, "waiting_for_change")
    [proposal] = found["proposals"]
    assert proposal["content"] == {k: v for k, v in CHANGE.items() if k != "reason"}
    assert proposal["reason"] == CHANGE["reason"]
    assert not service.running.lock.locked()


def test_a_rejections_reason_reaches_the_improver_and_it_proposes_again(
    client, improver
):
    again = CHANGE | {"reason": "Claims filed late are declined."}
    stub = improver(act("propose_change", **CHANGE), act("propose_change", **again))
    start_round()
    assert decide(client, "reject", "Too vague.").status_code == 202
    assert "Too vague." in last_message(stub)
    proposals = latest_round(client)["proposals"]
    assert [(p["status"], p["reason"]) for p in proposals] == [
        ("rejected", CHANGE["reason"]),
        ("waiting", again["reason"]),
    ]


def test_a_proposal_outside_the_models_allowed_goes_back_as_a_refusal(client, improver):
    stub = improver(act("propose_change", **CHANGE | {"model": "other/model"}))
    start_round()
    assert "other/model at low isn't allowed" in last_message(stub)
    found = latest_round(client)
    assert (found["proposals"], found["status"]) == ([], "finished")


def test_an_approval_while_a_dispatch_runs_is_refused(client, improver, monkeypatch):
    improver(act("propose_change", **CHANGE))
    start_round()
    only_waiting(SIX[:2])
    held = HeldStub()
    monkeypatch.setattr(harness, "model", lambda _: held)
    dispatch = threading.Thread(
        target=lambda: TestClient(service.app).post("/dispatches", json={"n": 2})
    )
    dispatch.start()
    assert held.entered.wait(5)
    refused = decide(client)
    assert refused.status_code == 409
    assert refused.json() == {"detail": "A dispatch is running"}
    held.release.set()
    dispatch.join(5)
    [proposal] = latest_round(client)["proposals"]
    assert proposal["status"] == "waiting"


def test_a_dispatch_while_a_rounds_stretch_runs_is_refused(
    client, improver, monkeypatch
):
    improver(act("propose_change", **CHANGE))
    held = HeldStub()
    monkeypatch.setattr(harness, "model", lambda _: held)
    working = threading.Thread(target=start_round)
    working.start()
    assert held.entered.wait(5)
    refused = TestClient(service.app).post("/dispatches", json={"n": 2})
    assert refused.status_code == 409
    assert refused.json() == {"detail": "Round 1 is running"}
    held.release.set()
    working.join(30)
    assert latest_round(client)["stage"] == "waiting_for_change"


def timed_out(*_):
    raise httpx.ReadTimeout("timed out")


def test_a_round_that_cant_open_lets_the_next_run_start(client, improver, monkeypatch):
    monkeypatch.setattr(service.improver, "open_round", timed_out)
    with pytest.raises(httpx.ReadTimeout):
        start_round()
    only_waiting(SIX[:2])
    started = TestClient(service.app).post("/dispatches", json={"n": 2})
    assert started.status_code == 202


def test_a_decision_that_cant_be_recorded_lets_the_next_run_start(
    client, improver, monkeypatch
):
    improver(act("propose_change", **CHANGE))
    start_round()
    found = latest_round(client)
    monkeypatch.setattr(improver_api, "record_proposal_decision", timed_out)
    body = {"proposal_id": found["proposals"][0]["proposal_id"], "decision": "approve"}
    body |= {"reason": "", "handler": "Dana Whitfield"}
    path = f"/rounds/{found['round_id']}/decision"
    with pytest.raises(httpx.ReadTimeout):
        TestClient(service.app).post(path, json=body)
    only_waiting(SIX[:2])
    started = TestClient(service.app).post("/dispatches", json={"n": 2})
    assert started.status_code == 202


def test_a_round_whose_work_fails_unexpectedly_is_stopped(
    client, improver, monkeypatch
):
    def fails(*_):
        raise KeyError("reason")

    monkeypatch.setattr(service.improver, "improve", fails)
    with pytest.raises(KeyError):
        start_round()
    found = latest_round(client)
    assert (found["status"], found["stopped_by"]) == ("stopped", "an error")
    assert not service.running.lock.locked()


def test_a_round_the_backend_or_model_fails_is_stopped_by_an_error(
    client, improver, monkeypatch
):
    monkeypatch.setattr(service.improver, "improve", timed_out)
    start_round()
    found = latest_round(client)
    assert (found["status"], found["stopped_by"]) == ("stopped", "an error")
    assert not service.running.lock.locked()


def backend_fails(*_):
    """The backend's failure, which isn't a refusal."""
    request = httpx.Request("POST", "http://backend.test/api/runs/run-1/finish")
    detail = {"detail": "The database is down"}
    response = httpx.Response(500, json=detail, request=request)
    raise httpx.HTTPStatusError("Server error", request=request, response=response)


def test_a_backend_failure_in_the_first_evaluations_stops_the_round(
    client, improver, monkeypatch
):
    stub = improver(act("read_results"))
    monkeypatch.setattr(api, "finish_run", backend_fails)
    round_id = start_round().json()["round_id"]
    found = latest_round(client)
    assert (found["status"], found["stopped_by"]) == ("stopped", "an error")
    assert [run["status"] for run in round_runs(client, round_id)] == ["stopped"]
    assert stub.prompts == []


def test_a_backend_failure_in_a_versions_evaluations_stops_the_round(
    client, improver, monkeypatch
):
    improver(act("propose_change", **CHANGE), act("run_evaluation"))
    start_round()
    monkeypatch.setattr(api, "finish_run", backend_fails)
    decide(client)
    found = latest_round(client)
    assert (found["status"], found["stopped_by"]) == ("stopped", "an error")
    assert found["verdict"] is None


def test_a_proposal_the_backend_finds_invalid_goes_back_as_text(client, improver):
    stub = improver(act("propose_change", **CHANGE | {"reason": ""}))
    start_round()
    assert latest_round(client)["proposals"] == []
    assert "reason: String should have at least 1 character" in last_message(stub)


def test_a_proposal_missing_an_argument_goes_back_to_the_improver(client, improver):
    stub = improver(act("propose_recipe", recipe=RECIPE["recipe"]))
    start_round()
    found = latest_round(client)
    assert (found["status"], found["proposals"]) == ("finished", [])
    assert "reason" in last_message(stub)


def test_a_dispatch_while_a_round_waits_for_a_handler_starts(client, improver):
    improver(act("propose_change", **CHANGE))
    start_round()
    only_waiting(SIX[:2])
    started = TestClient(service.app).post("/dispatches", json={"n": 2})
    assert started.status_code == 202


def test_an_approval_runs_the_evaluations_the_verdict_then_a_recipe(client, improver):
    stub = improver(
        act("propose_change", **CHANGE),
        act("run_evaluation"),
        act("propose_recipe", **RECIPE),
    )
    round_id = start_round().json()["round_id"]
    assert decide(client).status_code == 202
    tried = [run for run in round_runs(client, round_id) if run["version"] == 2]
    assert sorted(run["eval_set"] for run in tried) == [
        "evaluation",
        "held_out",
        "held_out",
    ]
    found = latest_round(client)
    assert (found["version"], found["stage"]) == (2, "waiting_for_recipe")
    assert found["verdict"] in ("kept", "rolled_back")
    verdict = stub.prompts[-1][-1].content
    assert f"version 2: {found['why']}" in verdict
    assert decide(client).status_code == 202
    recipe = improver_api.get_current_recipe()
    assert (recipe["version"], recipe["recipe"]) == (2, RECIPE["recipe"])
    assert latest_round(client)["status"] == "finished"


def test_a_second_change_goes_back_to_the_improver_without_reaching_a_handler(
    client, improver
):
    stub = improver(
        act("propose_change", **CHANGE),
        act("run_evaluation"),
        act("propose_change", **CHANGE),
    )
    start_round()
    decide(client)
    found = latest_round(client)
    assert [p["kind"] for p in found["proposals"]] == ["change"]
    assert (found["status"], found["version"]) == ("finished", 2)
    assert "a round tries only one" in last_message(stub)


def test_a_round_with_no_proposal_finishes_with_no_version_tried(client, improver):
    improver(act("read_results"))
    start_round()
    found = latest_round(client)
    assert (found["status"], found["version"]) == ("finished", None)


def test_a_stopped_round_starts_no_more_claims_or_model_calls(
    client, improver, monkeypatch
):
    values = client.get("/api/settings").json()["values"]
    client.put("/api/settings", json=values | {"round_claim_agents": 1})
    stub = improver(act("read_results"))
    held = HeldStub()
    monkeypatch.setattr(harness, "model", lambda _: held)
    working = threading.Thread(target=start_round)
    working.start()
    assert held.entered.wait(5)
    round_id = latest_round(client)["round_id"]
    assert client.post(f"/api/rounds/{round_id}/stop").status_code == 200
    held.release.set()
    working.join(30)
    [run] = round_runs(client, round_id)
    statuses = [c["status"] for c in api.get_run(run["run_id"])["claims"]]
    assert (run["status"], statuses.count("waiting")) == ("stopped", 24)
    assert stub.prompts == []
    assert latest_round(client)["status"] == "stopped"


def test_the_improver_makes_at_most_30_model_calls_one_tool_call_each(client, improver):
    stub = improver(*[act("read_results") for _ in range(40)])
    start_round()
    assert len(stub.prompts) == 30
    assert stub.bound
    assert all(kwargs["parallel_tool_calls"] is False for kwargs in stub.bound)
    with engine().connect() as db:
        assert db.scalar(select(func.count()).select_from(improver_calls)) == 30
    assert latest_round(client)["status"] == "finished"


def test_the_rounds_claims_are_tagged_and_the_improver_has_one_session(
    client, improver, recorder
):
    improver(act("propose_change", **CHANGE), act("run_evaluation"))
    round_id = start_round().json()["round_id"]
    decide(client)
    traced = list(zip(recorder.roots, recorder.tags, strict=True))
    assert [session for session, _ in traced if session == "Round 1"] == [
        "Round 1",
        "Round 1",
    ]
    claims = [tags for session, tags in traced if session != "Round 1"]
    run_ids = {run["run_id"] for run in round_runs(client, round_id)}
    assert len(claims) == 6 * 25
    assert {tags[1] for tags in claims} == {round_id}
    assert {tags[0] for tags in claims} == run_ids


def test_the_claim_agent_has_no_way_to_the_improvers_operations():
    def functions(module):
        return {
            name
            for name, found in inspect.getmembers(module, inspect.isfunction)
            if found.__module__ == module.__name__
        }

    assert functions(improver_api)
    assert not functions(api) & functions(improver_api)
