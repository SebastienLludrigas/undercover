import itertools
import json
import re
from functools import partial

import httpx
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field
from sqlalchemy import update

import agent.__main__ as cli
from agent import api, claim, harness, queue
from agent.tests.test_claim import STUB_MODEL, USAGE, decide, stop, stub
from agent.tools import QUEUE_TOOLS
from backend import agent_service
from backend.db import engine
from backend.tables import claims

SUMMARY = "Every claim in the run is worked."
DECISIONS = {"CLM-1001": ("approve", 420.0), "CLM-1010": ("approve", 1350.0)}
DECIDED = re.compile(r"  (approve|decline|refer)  ")
IDS = itertools.count()


def reply(message):
    usage = {"token_usage": USAGE, "model_name": STUB_MODEL}
    return ChatResult(generations=[ChatGeneration(message=message)], llm_output=usage)


def call(name, **args):
    tool_call = {"name": name, "args": args, "id": f"call-{next(IDS)}"}
    return AIMessage(content="", tool_calls=[tool_call])


class ClaimStub(GenericFakeChatModel):
    """A claim agent's stub: decides the claim it is asked about, or finishes
    without a decision while `failures` has some left for that claim."""

    failures: dict[str, int] = Field(default_factory=dict)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if isinstance(messages[-1], ToolMessage):
            return reply(AIMessage(content="Done."))
        claim_id = messages[-1].text.split()[-1].rstrip(".")
        if self.failures.get(claim_id):
            self.failures[claim_id] -= 1
            return reply(AIMessage(content="I could not decide this claim."))
        decision, payout = DECISIONS.get(claim_id, ("refer", 0.0))
        return reply(
            call(
                "record_decision",
                decision=decision,
                payout=payout,
                section="10. How we work out your payment",
                reason="The reason.",
            )
        )


class QueueStub(GenericFakeChatModel):
    """A queue agent's stub: plans an item for each waiting claim, works the items
    in turn, claims it hasn't tried first, and marks each from the line it gets
    back. With `stop_after`, it tries to finish once after working that many
    claims."""

    prompts: list[list[BaseMessage]] = Field(default_factory=list)
    todos: list[dict[str, str]] = Field(default_factory=list)
    updates: list[list[dict[str, str]]] = Field(default_factory=list)
    stop_after: int | None = None
    tried: list[str] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.prompts.append(messages)
        last = messages[-1]
        if isinstance(last, HumanMessage):
            return reply(self.resume(last.text) if self.todos else call("list_claims"))
        if last.name == "list_claims":
            claims = json.loads(last.text)
            self.todos = [
                {"content": c["claim_id"], "status": "to_do"}
                for c in claims
                if c["status"] == "waiting"
            ]
            return reply(self.update())
        if last.name == "work_claim":
            self.mark(last.text)
            return reply(self.update())
        return reply(self.next_step())

    def resume(self, text):
        planned = [t["content"] for t in self.todos]
        for claim_id in re.findall(r"CLM-\d+", text):
            if claim_id not in planned:
                self.todos.append({"content": claim_id, "status": "to_do"})
        return self.next_step()

    def next_step(self):
        current = [t for t in self.todos if t["status"] == "in_progress"]
        if current:
            self.tried.append(current[0]["content"])
            return call("work_claim", claim_id=current[0]["content"])
        to_do = [t for t in self.todos if t["status"] == "to_do"]
        to_do.sort(key=lambda t: t["content"] in self.tried)
        if not to_do or len(self.tried) == self.stop_after:
            self.stop_after = None
            return AIMessage(content=SUMMARY)
        to_do[0]["status"] = "in_progress"
        return self.update()

    def mark(self, line):
        item = next(t for t in self.todos if t["status"] == "in_progress")
        if line.endswith("back in the queue"):
            item["status"] = "to_do"
        elif DECIDED.search(line):
            item["status"] = "done"
        else:
            item["status"] = "left_for_handler"

    def update(self):
        todos = [dict(t) for t in self.todos]
        self.updates.append(todos)
        return call("update_todos", todos=todos)

    def statuses(self, claim_id):
        """The statuses a claim's item went through, without repeats."""
        found = [
            t["status"] for u in self.updates for t in u if t["content"] == claim_id
        ]
        return [status for status, _ in itertools.groupby(found)]


def claim_stub(**fields):
    return ClaimStub(messages=iter([]), **fields)


def queue_stub(**fields):
    return QueueStub(messages=iter([]), **fields)


def only_waiting(*claim_ids):
    """Leave only the given claims waiting."""
    with engine().begin() as db:
        db.execute(update(claims).values(status="decided"))
        db.execute(
            update(claims)
            .where(claims.c.claim_id.in_(claim_ids))
            .values(status="waiting")
        )


def open_run(client, cap):
    client.post("/api/runs", json={"run_id": "run-1", "cap": cap})


def work(client, cap, model=None, claim_model=None):
    """Open run-1 with the cap and work it on stubs; return the lines and stubs."""
    open_run(client, cap)
    model = model or queue_stub()
    lines = list(queue.work_queue("run-1", model, claim_model or claim_stub()))
    return lines, model


def status(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()["status"]


def decisions(client, claim_id):
    steps = client.get(f"/api/claims/{claim_id}/steps").json()
    calls = [json.loads(s["content"]) for s in steps if s["kind"] == "tool_call"]
    return [c for c in calls if c["name"] == "record_decision"]


def test_tools(client):
    operations = {
        operation["operationId"]
        for path in client.get("/openapi.json").json()["paths"].values()
        for operation in path.values()
    }
    names = [t.name for t in QUEUE_TOOLS]
    assert names == ["list_claims", "update_todos", "work_claim"]
    assert {"list_claims", "update_todos"} <= operations
    assert "work_claim" not in operations


def test_system_prompt_and_first_message(client):
    only_waiting("CLM-1001")
    _, model = work(client, 3)
    system, first = model.prompts[0]
    assert isinstance(system, SystemMessage)
    assert system.content == client.get("/api/instructions").json()["queue"]
    assert first.text == "Work the waiting claims in the queue, at most 3 claims."


def test_the_whole_queue(client, monkeypatch, capsys):
    only_waiting("CLM-1001", "CLM-1002", "CLM-1010")
    model = queue_stub()
    monkeypatch.setattr(
        queue,
        "work_queue",
        partial(queue.work_queue, llm=model, claim_llm=claim_stub()),
    )
    cli.main([])
    assert capsys.readouterr().out.splitlines() == [
        "CLM-1001  approve  $420.00",
        "CLM-1002  refer  $0.00",
        "CLM-1010  approve  $1,350.00  waiting for sign-off",
        SUMMARY,
    ]
    for claim_id in ["CLM-1001", "CLM-1002", "CLM-1010"]:
        assert len(decisions(client, claim_id)) == 1
    run = client.get("/api/runs/latest").json()
    assert run["cap"] == 3
    assert [(t["content"], t["status"]) for t in run["todos"]] == [
        ("CLM-1001", "done"),
        ("CLM-1002", "done"),
        ("CLM-1010", "done"),
    ]
    assert run["summary"] == SUMMARY
    assert run["finished_at"]
    assert model.statuses("CLM-1002") == ["to_do", "in_progress", "done"]


def test_the_cap(client, monkeypatch, capsys):
    only_waiting("CLM-1001", "CLM-1002", "CLM-1003", "CLM-1004")
    monkeypatch.setattr(
        queue,
        "work_queue",
        partial(queue.work_queue, llm=queue_stub(), claim_llm=claim_stub()),
    )
    cli.main(["--cap", "2"])
    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == [
        "CLM-1001  approve  $420.00",
        "CLM-1002  refer  $0.00",
    ]
    assert re.fullmatch(r"CLM-1003  Run \S+ has reached its cap of 2 claims", lines[2])
    assert status(client, "CLM-1003") == "waiting"
    assert status(client, "CLM-1004") == "waiting"
    assert decisions(client, "CLM-1003") == []
    assert client.get("/api/runs/latest").json()["remaining"] == []


def test_a_failed_claim_does_not_stop_the_run(client):
    only_waiting("CLM-1001", "CLM-1002", "CLM-1003")
    lines, _ = work(client, 3, claim_model=claim_stub(failures={"CLM-1002": 1}))
    assert lines[:3] == [
        "CLM-1001  approve  $420.00",
        "CLM-1002  failed: the agent finished without a decision; back in the queue",
        "CLM-1003  refer  $0.00",
    ]
    assert status(client, "CLM-1003") == "decided"


def test_a_failed_claim_is_tried_again(client):
    only_waiting("CLM-1001", "CLM-1002", "CLM-1003")
    claim_model = claim_stub(failures={"CLM-1002": 1})
    lines, model = work(client, 3, claim_model=claim_model)
    assert lines[3:] == ["CLM-1002  refer  $0.00", SUMMARY]
    assert status(client, "CLM-1002") == "decided"
    assert len(decisions(client, "CLM-1002")) == 1
    assert model.statuses("CLM-1002") == [
        "to_do",
        "in_progress",
        "to_do",
        "in_progress",
        "done",
    ]


def test_a_claim_that_fails_twice_is_left_for_a_handler(client):
    only_waiting("CLM-1001", "CLM-1002")
    lines, _ = work(client, 2, claim_model=claim_stub(failures={"CLM-1002": 2}))
    assert lines[-2:] == [
        "CLM-1002  failed: the agent finished without a decision; left for a handler",
        SUMMARY,
    ]
    assert status(client, "CLM-1002") == "left_for_handler"
    run = client.get("/api/runs/run-1").json()
    assert run["todos"][1] == {"content": "CLM-1002", "status": "left_for_handler"}
    assert run["summary"] == SUMMARY


def test_the_check_for_missed_claims(client):
    only_waiting("CLM-1001", "CLM-1002")
    lines, model = work(client, 2, queue_stub(stop_after=1))
    assert lines == [
        "CLM-1001  approve  $420.00",
        "CLM-1002  refer  $0.00",
        SUMMARY,
    ]
    reminders = [
        m.text
        for m in model.prompts[-1]
        if isinstance(m, HumanMessage) and "CLM-1002" in m.text
    ]
    assert len(reminders) == 1
    assert client.get("/api/runs/run-1").json()["remaining"] == []


def test_no_claims_waiting(client, capsys):
    only_waiting()
    cli.main([])
    assert capsys.readouterr().out == "No claims are waiting.\n"
    assert client.get("/api/runs/latest").json() is None


def service_away():
    """A client for the agent's service while it isn't running."""

    def refuse(request):
        raise httpx.ConnectError("Connection refused")

    return httpx.Client(base_url="http://agent", transport=httpx.MockTransport(refuse))


def test_the_next_run_carries_on_first_outside_the_cap(client, monkeypatch, capsys):
    only_waiting("CLM-1001", "CLM-1002", "CLM-1004", "CLM-1010")
    open_run(client, 2)
    stop("CLM-1001", "run-1", call("get_claim", claim_id="CLM-1001"))
    claim.work_claim("CLM-1010", "run-1", stub(decide("approve", 1350.0)))
    monkeypatch.setattr(agent_service, "client", service_away)
    client.post("/api/claims/CLM-1010/sign-off", json={"handler_id": "HND-01"})
    assert status(client, "CLM-1010") == "in_progress"
    monkeypatch.setattr(harness, "model", lambda: stub(decide("approve", 420.0)))
    monkeypatch.setattr(
        queue,
        "work_queue",
        partial(queue.work_queue, llm=queue_stub(), claim_llm=claim_stub()),
    )
    cli.main(["--cap", "1"])
    assert capsys.readouterr().out.splitlines()[:3] == [
        "CLM-1001  approve  $420.00",
        "CLM-1010  approve  $1,350.00",
        "CLM-1002  refer  $0.00",
    ]
    payment = client.get("/api/claims/CLM-1010").json()["payment"]
    assert payment["signed_off_by"] == "Dana Whitfield"
    assert status(client, "CLM-1004") == "waiting"


def test_a_stopped_run_is_finished_first(client, monkeypatch, capsys):
    only_waiting("CLM-1002")
    open_run(client, 1)
    monkeypatch.setattr(
        queue,
        "work_queue",
        partial(queue.work_queue, llm=queue_stub(), claim_llm=claim_stub()),
    )
    cli.main([])
    stopped = client.get("/api/runs/run-1").json()
    assert stopped["summary"] == "The run stopped before it finished."
    assert stopped["finished_at"]
    latest = client.get("/api/runs/latest").json()
    assert latest["run_id"] != "run-1"
    assert latest["summary"] == SUMMARY


def test_with_nothing_waiting_a_claim_in_progress_is_carried_on(
    client, monkeypatch, capsys
):
    only_waiting("CLM-1001")
    open_run(client, 1)
    stop("CLM-1001", "run-1", call("get_claim", claim_id="CLM-1001"))
    monkeypatch.setattr(harness, "model", lambda: stub(decide("approve", 420.0)))
    cli.main([])
    assert capsys.readouterr().out == (
        "CLM-1001  approve  $420.00\nNo claims are waiting.\n"
    )


def test_one_claim_finishes_its_run(client, monkeypatch, capsys):
    monkeypatch.setattr(harness, "model", claim_stub)
    cli.main(["CLM-1002"])
    assert capsys.readouterr().out == "CLM-1002  refer  $0.00\n"
    run = client.get("/api/runs/latest").json()
    assert run["summary"] == "CLM-1002  refer  $0.00"
    assert run["finished_at"]


def test_the_cap_must_be_at_least_one(client, monkeypatch, capsys):
    monkeypatch.setattr(queue, "work_queue", lambda run_id: iter([run_id]))
    with pytest.raises(SystemExit):
        cli.main(["--cap", "0"])
    assert "the cap must be at least 1" in capsys.readouterr().err
    assert client.get("/api/runs/latest").json() is None


def test_each_claim_is_a_root_run_in_its_own_session(client, recorder):
    only_waiting("CLM-1001", "CLM-1010")
    work(client, 2)
    sessions = [
        f"{claim_id}-{client.get(f'/api/claims/{claim_id}').json()['thread_id']}"
        for claim_id in ["CLM-1001", "CLM-1010"]
    ]
    assert sorted(recorder.roots) == sessions


def test_a_refusal_goes_back_to_the_queue_agent(client, monkeypatch):
    def refused(run_id, todos):
        return api.request("PUT", "/runs/run-9/todos", {"todos": todos})

    monkeypatch.setattr(api, "update_todos", refused)
    only_waiting("CLM-1001")
    _, model = work(client, 1)
    results = {
        message.text
        for prompt in model.prompts
        for message in prompt
        if isinstance(message, ToolMessage) and message.name == "update_todos"
    }
    assert results == {'{"detail":"Run run-9 not found"}'}
