import importlib
import os
import random
import sys
import threading
import time

import httpx
import pytest
from bedrock_agentcore.identity import auth as identity
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

import agent
from agent import api, credentials, entrypoint, harness, heartbeat, improver_api
from agent.tests.conftest import ACCEPTED, API_KEY, invoke, ping, settle
from agent.tests.test_claim import CHECK_USAGE, STUB_MODEL, USAGE, approve, saved
from agent.tests.test_dispatcher import SIX, ClaimStub, only_waiting
from backend.db import db_path
from backend.tests.test_rounds import open_round, propose
from backend.tests.test_runs import running_dispatch
from backend.tests.test_versions import add_version


@pytest.fixture
def referring(client, monkeypatch):
    """Leave six claims waiting, and give the agent a stub that refers each."""
    only_waiting(SIX)
    model = ClaimStub()
    monkeypatch.setattr(harness, "model", lambda _: model)
    monkeypatch.delenv("MODEL_NAME", raising=False)
    return model


class HeldStub(ClaimStub):
    """A referring stub that holds every claim until `release` is set, and sets
    `entered` once a claim is inside."""

    entered: threading.Event = Field(default_factory=threading.Event)
    release: threading.Event = Field(default_factory=threading.Event)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.entered.set()
        assert self.release.wait(5)
        return super()._generate(messages, stop, run_manager, **kwargs)


class ApprovingStub(ClaimStub):
    """A stub that approves each claim in `approve` for its payout, one reply of
    the suite's approval at each call, and refers the rest."""

    approve: dict[str, float] = Field(default_factory=dict)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        claim_id = messages[1].text.split()[-1].rstrip(".")
        if claim_id not in self.approve:
            return super()._generate(messages, stop, run_manager, **kwargs)
        replies = approve(claim_id, self.approve[claim_id])
        reply = replies[sum(isinstance(m, AIMessage) for m in messages)]
        usage = {"token_usage": USAGE, "model_name": STUB_MODEL}
        return ChatResult(generations=[ChatGeneration(message=reply)], llm_output=usage)


HEALTH = {"operation": "health"}
WORK_RUN = {"operation": "work_run", "run_id": "run-1"}
CARRY_ROUND_ON = {
    "operation": "carry_round_on",
    "round_id": "round-1",
    "proposal_id": 1,
}
TINY = ["CLM-1007", "CLM-1015", "CLM-1017", "CLM-1020", "CLM-1021"]
PAYLOADS = [
    HEALTH,
    WORK_RUN,
    {"operation": "work_round", "round_id": "round-1"},
    CARRY_ROUND_ON,
    {"operation": "stop_round", "round_id": "round-1"},
    {"operation": "resume_claim", "claim_id": "CLM-1010"},
]
"""A payload of each operation, with every input."""


def dispatch(client, n=3):
    """Start a dispatch on the queue page; the app hands it over to the agent,
    and the answer comes once its work has ended."""
    return client.post("/api/dispatches", json={"n": n})


def evaluate(client, n=5):
    """Start an evaluation of the evaluation set's tiny claims on the
    Scoreboard, which the agent works before the answer comes."""
    body = {"n": n, "eval_set": "evaluation", "tiny": True}
    return client.post("/api/evaluations", json=body)


def work_run(run_id):
    return {"operation": "work_run", "run_id": run_id}


PROVIDERS = {
    "OPENROUTER_API_KEY": "openrouter",
    "UNDERCOVER_API_KEY": "undercover",
    "DATABASE_URL": "database",
}
"""The settings the deployment keeps in Identity, with their providers' names."""


def latest(client):
    return client.get("/api/dispatches/latest").json()


def latest_evaluation(client):
    return api.get_run(client.get("/api/evaluations").json()[0]["run_id"])


def test_importing_the_app_opens_nothing(monkeypatch):
    def opened(*args, **kwargs):
        raise AssertionError("Opened at import")

    monkeypatch.setattr(harness, "open_pool", opened)
    monkeypatch.setattr(identity, "IdentityClient", opened)
    monkeypatch.setattr(api, "client", opened)
    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/undercover")
    monkeypatch.setenv("AGENTCORE_CREDENTIAL_OPENROUTER_API_KEY_NAME", "openrouter")
    for name in ["entrypoint", "work", "credentials"]:
        monkeypatch.delitem(sys.modules, f"agent.{name}")
        monkeypatch.setattr(agent, name, getattr(agent, name))
    threads = threading.active_count()
    fresh = importlib.import_module("agent.entrypoint")
    assert threading.active_count() == threads
    with TestClient(fresh.app) as started:
        assert started.get("/ping").json()["status"] == "Healthy"


def identity_stand_in(values, fetched):
    """A stand-in for requires_api_key, which gives each provider's value from
    values and records each fetch."""

    def requires_api_key(*, provider_name):
        def wrap(function):
            def call():
                fetched.append(provider_name)
                return function(api_key=values[provider_name])

            return call

        return wrap

    return requires_api_key


@pytest.fixture
def on_runtime(client, monkeypatch):
    """Put the agent on Runtime, with its three settings in a stand-in for
    Identity, and return the values, the providers fetched from and the pools
    opened. The backend in the test's process reads the same settings, so the
    database's value is its SQLite file and the agent's key is the one it
    expects."""
    values = {
        "openrouter": "the-openrouter-key",
        "undercover": API_KEY,
        "database": f"sqlite:///{db_path()}",
    }
    fetched, opened = [], []
    stand_in = identity_stand_in(values, fetched)
    monkeypatch.setattr(credentials, "requires_api_key", stand_in)
    for name, provider in PROVIDERS.items():
        monkeypatch.setenv(f"AGENTCORE_CREDENTIAL_{name}_NAME", provider)
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(
        harness, "pool", lambda: opened.append(os.getenv("DATABASE_URL"))
    )
    return values, fetched, opened


def test_on_runtime_the_first_request_gets_ready_once(on_runtime, monkeypatch):
    values, fetched, opened = on_runtime
    seeds = []
    monkeypatch.setattr(random, "seed", lambda *args: seeds.append(args))
    assert invoke(HEALTH, headers={}).json() == {"healthy": True}
    assert sorted(fetched) == sorted(PROVIDERS.values())
    for name, provider in PROVIDERS.items():
        assert os.environ[name] == values[provider]
    assert (seeds, opened) == ([()], [values["database"]])
    assert invoke(HEALTH, headers={}).json() == {"healthy": True}
    assert (len(fetched), len(opened), len(seeds)) == (len(PROVIDERS), 1, 1)


@pytest.mark.usefixtures("on_runtime")
def test_on_runtime_a_request_needs_no_key():
    stop = {"operation": "stop_round", "round_id": "round-1"}
    assert invoke(stop, headers={}).json() == ACCEPTED


def test_when_getting_ready_fails_the_next_request_tries_again(client, monkeypatch):
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    failed = invoke(HEALTH)
    assert failed.status_code == 503
    assert failed.json() == {
        "error": "The agent couldn't get ready: "
        "UNDERCOVER_API_KEY is missing. Add it to .env"
    }
    monkeypatch.setenv("UNDERCOVER_API_KEY", API_KEY)
    assert invoke(HEALTH).json() == {"healthy": True}


def test_getting_ready_stops_nothing(client):
    running_dispatch(client)
    with TestClient(entrypoint.app):
        assert invoke(HEALTH).json() == {"healthy": True}
    assert api.get_run("run-1")["status"] == "running"


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer the-wrong-key"}, {"Authorization": API_KEY}],
    ids=["no key", "a wrong key", "no bearer"],
)
def test_off_runtime_a_request_needs_the_key(headers):
    refused = invoke(WORK_RUN, headers=headers)
    assert refused.status_code == 401
    assert refused.json() == {"error": "This needs the agent's API key"}
    assert invoke(HEALTH, headers=headers).json() == {"healthy": True}


TAGS = ", ".join(f"'{p['operation']}'" for p in PAYLOADS)
NOT_AN_OBJECT = "Input should be a valid dictionary or object to extract fields from"
WRONG = {
    "unknown": (
        {"operation": "start_dispatch", "n": 3},
        "Input tag 'start_dispatch' found using 'operation' does not match any "
        f"of the expected tags: {TAGS}",
    ),
    "no operation": (
        {"run_id": "run-1"},
        "Unable to extract tag using discriminator 'operation'",
    ),
    "missing": ({"operation": "work_run"}, "run_id: Field required"),
    "wrong type": (
        CARRY_ROUND_ON | {"proposal_id": "1"},
        "proposal_id: Input should be a valid integer",
    ),
    "not a string": (
        WORK_RUN | {"run_id": 1},
        "run_id: Input should be a valid string",
    ),
    "extra": (WORK_RUN | {"n": 3}, "n: Extra inputs are not permitted"),
    "empty": (
        {"operation": "work_round", "round_id": ""},
        "round_id: String should have at least 1 character",
    ),
    "not an object": ([WORK_RUN], NOT_AN_OBJECT),
}


@pytest.mark.usefixtures("client")
def test_the_agent_apps_operations():
    assert [payload["operation"] for payload in PAYLOADS] == [
        "health",
        "work_run",
        "work_round",
        "carry_round_on",
        "stop_round",
        "resume_claim",
    ]
    error = invoke({"operation": "unknown"}).json()["error"]
    assert error.endswith(f"of the expected tags: {TAGS}")


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize(("payload", "error"), WRONG.values(), ids=WRONG.keys())
def test_a_payload_that_isnt_an_operation_is_a_400_that_says_why(payload, error):
    answer = invoke(payload)
    assert (answer.status_code, answer.json()) == (400, {"error": error})


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize("payload", PAYLOADS, ids=[p["operation"] for p in PAYLOADS])
def test_every_operations_inputs_are_required(payload):
    for name in set(payload) - {"operation"}:
        answer = invoke({k: v for k, v in payload.items() if k != name})
        assert answer.status_code == 400, name
        assert answer.json() == {"error": f"{name}: Field required"}


def test_ping_is_busy_while_work_goes_and_healthy_once_it_ends(monkeypatch):
    errors = []
    monkeypatch.setattr(threading, "excepthook", errors.append)
    release = threading.Event()

    def work():
        assert release.wait(5)

    def fails():
        assert release.wait(5)
        raise KeyError("lost")

    assert ping() == "Healthy"
    entrypoint.start_work("works", work)
    entrypoint.start_work("fails", fails)
    assert ping() == "HealthyBusy"
    release.set()
    settle()
    assert [type(error.exc_value) for error in errors] == [KeyError]


def test_a_run_is_accepted_at_once_and_worked_on_a_thread(client, monkeypatch):
    only_waiting(SIX)
    running_dispatch(client)
    model = HeldStub()
    monkeypatch.setattr(harness, "model", lambda _: model)
    monkeypatch.delenv("MODEL_NAME", raising=False)
    assert invoke(WORK_RUN).json() == ACCEPTED
    assert model.entered.wait(5)
    assert ping() == "HealthyBusy"
    model.release.set()
    settle()
    run = api.get_run("run-1")
    assert run["status"] == "finished"
    assert sorted(c["claim_id"] for c in run["claims"]) == SIX
    assert all(c["status"] == "decided" for c in run["claims"])
    assert run["cost"] == pytest.approx(6 * (USAGE["cost"] + CHECK_USAGE["cost"]))
    assert run["seconds"] is not None


def test_a_dispatch_from_the_queue_page_is_worked_by_the_agent(client, referring):
    started = dispatch(client)
    assert started.status_code == 202
    run = api.get_run(started.json()["run_id"])
    assert (run["kind"], run["n"], run["model"], run["reasoning_effort"]) == (
        "dispatch",
        3,
        "openai/gpt-6-luna",
        "low",
    )
    assert run["status"] == "finished"
    assert sorted(c["claim_id"] for c in run["claims"]) == SIX


def test_work_run_refuses_a_run_that_isnt_running(client):
    running_dispatch(client)
    api.finish_run("run-1")
    assert invoke(WORK_RUN).json() == {"refused": "Run run-1 isn't running"}
    assert invoke(work_run("run-9")).json() == {"refused": "Run run-9 not found"}


def test_the_agent_keeps_no_one_at_a_time_of_its_own(client, monkeypatch):
    only_waiting(SIX[:2])
    running_dispatch(client, "run-1", 1)
    running_dispatch(client, "run-2", 1)
    model = HeldStub()
    monkeypatch.setattr(harness, "model", lambda _: model)
    assert invoke(work_run("run-1")).json() == ACCEPTED
    assert model.entered.wait(5)
    assert invoke(work_run("run-2")).json() == ACCEPTED
    model.release.set()
    settle()
    assert {api.get_run(r)["status"] for r in ["run-1", "run-2"]} == {"finished"}


def test_a_runs_heartbeats_reach_the_app_while_it_works_and_not_after(
    client, monkeypatch
):
    only_waiting(SIX[:1])
    running_dispatch(client)
    monkeypatch.setattr(heartbeat, "INTERVAL", 0.01)
    heard, run_heartbeat = [], api.run_heartbeat
    monkeypatch.setattr(
        api, "run_heartbeat", lambda run_id: heard.append(run_heartbeat(run_id))
    )
    model = HeldStub()
    monkeypatch.setattr(harness, "model", lambda _: model)
    invoke(WORK_RUN)
    assert model.entered.wait(5)
    time.sleep(0.1)
    model.release.set()
    settle()
    count = len(heard)
    assert count >= 3
    assert {found["run_id"] for found in heard} == {"run-1"}
    time.sleep(0.05)
    assert len(heard) == count


def test_a_run_whose_work_fails_stops_only_itself_with_its_error(
    client, referring, monkeypatch, caplog
):
    open_round(client)
    propose(client)
    running_dispatch(client)

    def unreachable(run_id):
        raise httpx.ConnectError("Connection refused")

    listed = api.list_claims_to_work
    monkeypatch.setattr(api, "list_claims_to_work", unreachable)
    assert invoke(WORK_RUN).json() == ACCEPTED
    settle()
    stopped = api.get_run("run-1")
    assert (stopped["status"], stopped["stop_reason"]) == (
        "stopped",
        "Connection refused",
    )
    assert "Connection refused" in caplog.text
    assert improver_api.get_round("round-1")["status"] == "open"
    monkeypatch.setattr(api, "list_claims_to_work", listed)
    assert dispatch(client).status_code == 202
    assert latest(client)["status"] == "finished"


def test_a_run_whose_work_fails_on_an_unexpected_error_is_stopped_with_why(
    client, monkeypatch
):
    errors = []
    monkeypatch.setattr(threading, "excepthook", errors.append)
    running_dispatch(client)

    def no_key(version):
        raise KeyError("OPENROUTER_API_KEY")

    monkeypatch.setattr(harness, "model", no_key)
    assert invoke(WORK_RUN).json() == ACCEPTED
    settle()
    stopped = api.get_run("run-1")
    assert (stopped["status"], stopped["stop_reason"]) == (
        "stopped",
        "The run's work stopped on an unexpected error",
    )
    assert [type(error.exc_value) for error in errors] == [KeyError]
    assert dispatch(client).status_code == 202


def test_the_backends_client_retries_a_refused_connection():
    with api.client() as http:
        transport = http._transport
        assert isinstance(transport, httpx.HTTPTransport)
        assert transport._pool._retries == 5


def test_an_evaluation_works_its_copies_and_leaves_the_queue_as_it_was(
    client, monkeypatch
):
    model = ApprovingStub(approve={"CLM-1021-E1": 2000.0})
    monkeypatch.setattr(harness, "model", lambda _: model)
    monkeypatch.delenv("MODEL_NAME", raising=False)
    queue = client.get("/api/claims").json()
    assert evaluate(client).status_code == 202
    assert client.get("/api/claims").json() == queue
    run = latest_evaluation(client)
    assert {k: run[k] for k in ["kind", "eval_set", "tiny", "n", "status"]} == {
        "kind": "evaluation",
        "eval_set": "evaluation",
        "tiny": True,
        "n": 5,
        "status": "finished",
    }
    assert (run["model"], run["reasoning_effort"]) == ("openai/gpt-6-luna", "low")
    copies = {c["claim_id"]: c for c in run["claims"]}
    assert sorted(copies) == [f"{c}-E1" for c in TINY]
    assert copies.pop("CLM-1021-E1")["status"] == "waiting_for_sign_off"
    assert {c["status"] for c in copies.values()} == {"decided"}
    assert saved(client, "CLM-1021-E1").next == ()
    model_calls = 5 + 2
    assert run["cost"] == pytest.approx(
        model_calls * USAGE["cost"] + 5 * CHECK_USAGE["cost"]
    )
    assert all(c["started_at"] for c in run["claims"])


def test_a_dispatch_remembers_each_claim_it_decides(client, referring, memory):
    dispatch(client)
    run = api.get_run(latest(client)["run_id"])
    assert {c["status"] for c in run["claims"]} == {"decided"}
    assert sorted({session for _, session, _ in memory.events}) == SIX
    assert len(memory.events) == 2 * len(SIX)
    assert "search_memory" in [t.name for t in referring.bound]


def test_an_evaluation_has_no_memory(client, referring, memory):
    evaluate(client)
    run = latest_evaluation(client)
    assert {c["status"] for c in run["claims"]} == {"decided"}
    assert memory.built == memory.events == []
    assert "search_memory" not in [t.name for t in referring.bound]


class PromptStub(ClaimStub):
    """A referring stub that keeps the system prompt of each call."""

    systems: list[str] = Field(default_factory=list)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.systems.append(messages[0].text)
        return super()._generate(messages, stop, run_manager, **kwargs)


def test_the_claim_agents_are_built_from_the_runs_version(client, monkeypatch):
    add_version(2, instructions="Version 2's instructions.")
    only_waiting(SIX[:1])
    model = PromptStub()
    built = []
    monkeypatch.setattr(
        harness, "model", lambda version: built.append(version) or model
    )
    monkeypatch.delenv("MODEL_NAME", raising=False)
    dispatch(client)
    run = api.get_run(latest(client)["run_id"])
    assert (run["version"], run["model"], run["reasoning_effort"]) == (
        2,
        "openai/gpt-6-luna",
        "medium",
    )
    assert [version["version"] for version in built] == [2]
    assert model.systems == ["Version 2's instructions."]


def test_a_scoreboard_evaluation_records_the_current_version(client, monkeypatch):
    add_version(2)
    monkeypatch.setattr(harness, "model", lambda _: ClaimStub())
    evaluate(client)
    assert latest_evaluation(client)["version"] == 2


def test_with_model_name_a_run_records_its_model_at_default(client, monkeypatch):
    only_waiting(SIX[:1])
    monkeypatch.setattr(harness, "model", lambda _: ClaimStub())
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    dispatch(client)
    run = api.get_run(latest(client)["run_id"])
    assert (run["model"], run["reasoning_effort"]) == ("openrouter/free", "default")
