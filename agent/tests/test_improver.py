import inspect
import itertools
import json
import threading
import time

import httpx
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatResult
from pydantic import Field
from sqlalchemy import func, select

from agent import api, harness, heartbeat, improver_api, work
from agent.improver import INSTRUCTIONS
from agent.tests.conftest import ACCEPTED, invoke, settle
from agent.tests.test_claim import STUB_MODEL, USAGE
from agent.tests.test_dispatcher import SIX, ClaimStub, only_waiting
from agent.tests.test_entrypoint import HeldStub, dispatch, work_run
from agent.tools import CLAIM_TOOLS, search_memory
from backend.db import engine
from backend.tables import improver_calls
from backend.tests.test_rounds import open_round
from backend.tests.test_runs import running_dispatch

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


def start_round(client):
    """Start a round on the Improvement page; the app hands it over to the agent,
    and the answer comes once its stretch has ended."""
    return client.post("/api/rounds")


def work_round(round_id):
    return {"operation": "work_round", "round_id": round_id}


def carry_round_on(round_id, proposal_id):
    payload = {"round_id": round_id, "proposal_id": proposal_id}
    return {"operation": "carry_round_on"} | payload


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
    assert start_round(client).status_code == 202
    round_id = latest_round(client)["round_id"]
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


def test_a_rejections_reason_reaches_the_improver_and_it_proposes_again(
    client, improver
):
    again = CHANGE | {"reason": "Claims filed late are declined."}
    stub = improver(act("propose_change", **CHANGE), act("propose_change", **again))
    start_round(client)
    assert decide(client, "reject", "Too vague.").status_code == 202
    assert "Too vague." in last_message(stub)
    proposals = latest_round(client)["proposals"]
    assert [(p["status"], p["reason"]) for p in proposals] == [
        ("rejected", CHANGE["reason"]),
        ("waiting", again["reason"]),
    ]


def test_a_proposal_outside_the_models_allowed_goes_back_as_a_refusal(client, improver):
    stub = improver(act("propose_change", **CHANGE | {"model": "other/model"}))
    start_round(client)
    assert "other/model at low isn't allowed" in last_message(stub)
    found = latest_round(client)
    assert (found["proposals"], found["status"]) == ([], "finished")


def test_an_approval_while_a_dispatch_runs_is_refused(client, improver, monkeypatch):
    improver(act("propose_change", **CHANGE))
    start_round(client)
    only_waiting(SIX[:2])
    running_dispatch(client, "run-9")
    held = HeldStub()
    monkeypatch.setattr(harness, "model", lambda _: held)
    assert invoke(work_run("run-9")).json() == ACCEPTED
    assert held.entered.wait(5)
    refused = decide(client)
    assert refused.status_code == 409
    assert refused.json() == {"detail": "A dispatch is running"}
    held.release.set()
    settle()
    [proposal] = latest_round(client)["proposals"]
    assert proposal["status"] == "waiting"


def test_a_dispatch_while_a_rounds_stretch_runs_is_refused(
    client, improver, monkeypatch
):
    improver(act("propose_change", **CHANGE))
    open_round(client, "round-9")
    held = HeldStub()
    monkeypatch.setattr(harness, "model", lambda _: held)
    assert invoke(work_round("round-9")).json() == ACCEPTED
    assert held.entered.wait(5)
    assert dispatch(client).json() == {"detail": "Round 1 is running"}
    held.release.set()
    settle()
    assert latest_round(client)["stage"] == "waiting_for_change"


def timed_out(*_):
    raise httpx.ReadTimeout("timed out")


def test_a_round_the_agent_cant_read_is_stopped_and_the_next_run_starts(
    client, improver, monkeypatch
):
    monkeypatch.setattr(improver_api, "get_round", timed_out)
    failed = start_round(client)
    detail = "The agent couldn't take the work: timed out"
    assert (failed.status_code, failed.json()) == (502, {"detail": detail})
    found = latest_round(client)
    assert (found["status"], found["stop_reason"]) == ("stopped", detail)
    only_waiting(SIX[:2])
    assert dispatch(client).status_code == 202


def test_a_review_the_agent_cant_take_is_cleared_and_the_next_run_starts(
    client, improver, monkeypatch
):
    improver(act("propose_change", **CHANGE))
    start_round(client)
    monkeypatch.setattr(improver_api, "get_round", timed_out)
    failed = decide(client)
    detail = "The agent couldn't take the work: timed out"
    assert (failed.status_code, failed.json()) == (502, {"detail": detail})
    found = latest_round(client)
    assert (found["stage"], found["proposals"][0]["status"]) == (
        "waiting_for_change",
        "waiting",
    )
    only_waiting(SIX[:2])
    assert dispatch(client).status_code == 202


def test_work_round_refuses_a_round_that_isnt_open(client, improver):
    improver(act("read_results"))
    start_round(client)
    round_id = latest_round(client)["round_id"]
    assert invoke(work_round(round_id)).json() == {"refused": "Round 1 isn't open"}
    answer = invoke(work_round("round-9")).json()
    assert answer == {"refused": "Round round-9 not found"}


def test_carry_round_on_refuses_a_proposal_with_no_review(client, improver):
    improver(act("propose_change", **CHANGE))
    start_round(client)
    found = latest_round(client)
    proposal_id = found["proposals"][0]["proposal_id"]
    answer = invoke(carry_round_on(found["round_id"], proposal_id)).json()
    assert answer == {"refused": f"Proposal {proposal_id} has no review"}
    answer = invoke(carry_round_on(found["round_id"], 99)).json()
    assert answer == {"refused": "Proposal 99 not found"}
    client.post(f"/api/rounds/{found['round_id']}/stop")
    answer = invoke(carry_round_on(found["round_id"], proposal_id)).json()
    assert answer == {"refused": "Round 1 isn't open"}


def test_a_rounds_heartbeats_reach_the_app_while_it_works_and_not_after(
    client, improver, monkeypatch
):
    improver(act("read_results"))
    open_round(client)
    monkeypatch.setattr(heartbeat, "INTERVAL", 0.01)
    heard, round_heartbeat = [], improver_api.round_heartbeat
    monkeypatch.setattr(
        improver_api,
        "round_heartbeat",
        lambda round_id: heard.append(round_heartbeat(round_id)),
    )
    held = HeldStub()
    monkeypatch.setattr(harness, "model", lambda _: held)
    invoke(work_round("round-1"))
    assert held.entered.wait(5)
    time.sleep(0.1)
    held.release.set()
    settle()
    count = len(heard)
    assert count >= 3
    assert {found["round_id"] for found in heard} == {"round-1"}
    time.sleep(0.05)
    assert len(heard) == count


def test_a_round_whose_work_fails_unexpectedly_is_stopped(
    client, improver, monkeypatch
):
    def fails(*_):
        raise KeyError("reason")

    errors = []
    monkeypatch.setattr(threading, "excepthook", errors.append)
    monkeypatch.setattr("agent.improver.improve", fails)
    assert start_round(client).status_code == 202
    assert [type(error.exc_value) for error in errors] == [KeyError]
    found = latest_round(client)
    assert (found["status"], found["stop_reason"]) == ("stopped", work.ROUND_FAILED)


def test_a_round_the_backend_or_model_fails_is_stopped_by_an_error(
    client, improver, monkeypatch
):
    monkeypatch.setattr("agent.improver.improve", timed_out)
    start_round(client)
    found = latest_round(client)
    assert (found["status"], found["stop_reason"]) == ("stopped", "timed out")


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
    start_round(client)
    round_id = latest_round(client)["round_id"]
    found = latest_round(client)
    assert (found["status"], found["stop_reason"]) == ("stopped", "Server error")
    [run] = round_runs(client, round_id)
    assert (run["status"], run["stop_reason"]) == ("stopped", "Server error")
    assert stub.prompts == []


def test_a_backend_failure_in_a_versions_evaluations_stops_the_round(
    client, improver, monkeypatch
):
    improver(act("propose_change", **CHANGE), act("run_evaluation"))
    start_round(client)
    monkeypatch.setattr(api, "finish_run", backend_fails)
    decide(client)
    found = latest_round(client)
    assert (found["status"], found["stop_reason"]) == ("stopped", "Server error")
    assert found["verdict"] is None


def test_a_proposal_the_backend_finds_invalid_goes_back_as_text(client, improver):
    stub = improver(act("propose_change", **CHANGE | {"reason": ""}))
    start_round(client)
    assert latest_round(client)["proposals"] == []
    assert "reason: String should have at least 1 character" in last_message(stub)


def test_a_proposal_missing_an_argument_goes_back_to_the_improver(client, improver):
    stub = improver(act("propose_recipe", recipe=RECIPE["recipe"]))
    start_round(client)
    found = latest_round(client)
    assert (found["status"], found["proposals"]) == ("finished", [])
    assert "reason" in last_message(stub)


def test_a_dispatch_while_a_round_waits_for_a_handler_starts(client, improver):
    improver(act("propose_change", **CHANGE))
    start_round(client)
    only_waiting(SIX[:2])
    assert dispatch(client).status_code == 202


def test_an_approval_runs_the_evaluations_the_verdict_then_a_recipe(client, improver):
    stub = improver(
        act("propose_change", **CHANGE),
        act("run_evaluation"),
        act("propose_recipe", **RECIPE),
    )
    start_round(client)
    round_id = latest_round(client)["round_id"]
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
    start_round(client)
    decide(client)
    found = latest_round(client)
    assert [p["kind"] for p in found["proposals"]] == ["change"]
    assert (found["status"], found["version"]) == ("finished", 2)
    assert "a round tries only one" in last_message(stub)


def test_a_round_with_no_proposal_finishes_with_no_version_tried(client, improver):
    improver(act("read_results"))
    start_round(client)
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
    working = threading.Thread(target=lambda: start_round(client))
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
    start_round(client)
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
    start_round(client)
    round_id = latest_round(client)["round_id"]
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
