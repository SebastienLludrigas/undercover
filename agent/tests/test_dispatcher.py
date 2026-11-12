import operator
import threading
import time
from collections.abc import Iterator
from functools import partial
from typing import Annotated, TypedDict

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, Send
from pydantic import Field, PrivateAttr
from sqlalchemy import update

from agent import api, claim, dispatcher, harness
from agent.tests.test_claim import (
    RATE_LIMIT,
    STUB_MODEL,
    TIMEOUT,
    USAGE,
    backend_claim,
    call,
    decide,
    names,
    open_dispatch,
    records,
    saved,
    stop,
)
from backend.db import engine
from backend.tables import claims, work_times

SIX = ["CLM-1001", "CLM-1002", "CLM-1003", "CLM-1004", "CLM-1005", "CLM-1006"]
TWO = ["CLM-1001", "CLM-1002"]


class ClaimStub(GenericFakeChatModel):
    """A claim agent's stub for a dispatch: it refers the claim it is asked about.
    While `raises` has some left for a claim it raises `error`, and while
    `failures` has some left it finishes without a decision. It counts the claims
    inside it at once, and sleeps briefly on each call."""

    messages: Iterator[AIMessage | str] = Field(default_factory=lambda: iter([]))
    raises: dict[str, int] = Field(default_factory=dict)
    error: Exception = RATE_LIMIT
    failures: dict[str, int] = Field(default_factory=dict)
    calls: dict[str, int] = Field(default_factory=dict)
    inside: int = 0
    most: int = 0
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        claim_id = messages[1].text.split()[-1].rstrip(".")
        with self._lock:
            self.inside += 1
            self.most = max(self.most, self.inside)
            self.calls[claim_id] = self.calls.get(claim_id, 0) + 1
        time.sleep(0.02)
        with self._lock:
            self.inside -= 1
            if self.raises.get(claim_id):
                self.raises[claim_id] -= 1
                raise self.error
            failing = self.failures.get(claim_id, 0)
            self.failures[claim_id] = max(failing - 1, 0)
        reply = (
            AIMessage(content="I could not decide.") if failing else decide("refer", 0)
        )
        usage = {"token_usage": USAGE, "model_name": STUB_MODEL}
        return ChatResult(generations=[ChatGeneration(message=reply)], llm_output=usage)


def only_waiting(claim_ids):
    """Leave only these claims waiting: the rest of the queue is left for a
    handler."""
    with engine().begin() as db:
        db.execute(
            update(claims)
            .where(claims.c.claim_id.not_in(claim_ids))
            .values(status="left_for_handler")
        )


def run_dispatch(client, model, run_id="run-1", n=3, resuming=()):
    open_dispatch(client, run_id, n)
    work = partial(claim.work, llm=model)
    return dispatcher.dispatch(run_id, n, set(resuming), work)


def refer(claim_id):
    return f"{claim_id}  refer  $0.00"


def run_claim_ids(run_id):
    return [c["claim_id"] for c in api.get_run(run_id)["claims"]]


def test_the_dispatcher_follows_the_design(real_dispatch_retry):
    graph = dispatcher.dispatcher()
    drawn = graph.get_graph()
    assert set(drawn.nodes) == {
        "__start__",
        "list_claims",
        "work_claim",
        "finish_run",
        "__end__",
    }
    assert {(edge.source, edge.target) for edge in drawn.edges} == {
        ("__start__", "list_claims"),
        ("list_claims", "work_claim"),
        ("list_claims", "finish_run"),
        ("work_claim", "finish_run"),
        ("finish_run", "__end__"),
    }
    assert graph.builder.nodes["work_claim"].retry_policy == dispatcher.RETRY
    assert real_dispatch_retry == RetryPolicy(
        retry_on=harness.TRANSIENT, initial_interval=10, max_attempts=3
    )


def test_in_the_tests_the_worker_retries_at_once(real_dispatch_retry):
    assert (
        real_dispatch_retry._replace(initial_interval=0, jitter=False)
        == dispatcher.RETRY
    )
    assert dispatcher.RETRY.max_attempts == 3


def test_langgraph_reraises_a_handled_error_from_a_fan_out():
    """LangGraph 1.2.12 re-raises an error that a node's error_handler handled when
    the node runs beside another, which is why the worker settles its last try
    itself. When this test fails, the worker can move to error_handler."""

    class Lines(TypedDict):
        lines: Annotated[list[str], operator.add]

    class Claim(TypedDict):
        claim_id: str

    handled = []

    def work(state: Claim) -> dict[str, list[str]]:
        if state["claim_id"] == "bad":
            raise ValueError("a bad claim")
        return {"lines": [state["claim_id"]]}

    def handle(state: Claim) -> dict[str, list[str]]:
        handled.append(state["claim_id"])
        return {"lines": ["handled"]}

    builder = StateGraph(Lines)
    builder.add_node("work", work, error_handler=handle)
    sends = [Send("work", Claim(claim_id="good")), Send("work", Claim(claim_id="bad"))]
    builder.add_conditional_edges(START, lambda _: sends, ["work"])
    builder.add_edge("work", END)
    with pytest.raises(ValueError, match="a bad claim"):
        builder.compile().invoke({"lines": []})
    assert handled == ["bad"]


def test_a_dispatch_works_n_claims_at_once(client):
    only_waiting(SIX)
    model = ClaimStub()
    lines = run_dispatch(client, model, n=2)
    assert sorted(lines) == [refer(claim_id) for claim_id in SIX]
    assert model.most == 2
    run = api.get_run("run-1")
    assert run["status"] == "finished"
    assert run["summary"]["referred"] == 6
    oldest_first = ["CLM-1001", "CLM-1003", "CLM-1004", "CLM-1005", "CLM-1002"]
    assert run_claim_ids("run-1") == [*oldest_first, "CLM-1006"]
    assert all(c["status"] == "decided" for c in run["claims"])


def test_a_dispatch_with_no_claims_finishes(client):
    only_waiting([])
    assert run_dispatch(client, ClaimStub()) == []
    run = api.get_run("run-1")
    assert run["status"] == "finished"
    assert run["claims"] == []


def test_a_dispatch_carries_on_a_claim_left_in_progress(client):
    only_waiting(TWO)
    open_dispatch(client, "run-1")
    api.record_run_claims("run-1", TWO)
    stop("CLM-1001", "run-1", call("get_claim", claim_id="CLM-1001"))
    stopped = backend_claim(client, "CLM-1001")
    lines = run_dispatch(client, ClaimStub(), "run-2")
    assert sorted(lines) == [refer("CLM-1001"), refer("CLM-1002")]
    found = backend_claim(client, "CLM-1001")
    assert found["thread_id"] == stopped["thread_id"]
    assert found["attempts"] == 0
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert names(steps).count("record_decision") == 1
    assert "CLM-1001" in run_claim_ids("run-1")
    assert "CLM-1001" in run_claim_ids("run-2")


def test_a_claim_being_resumed_is_skipped(client):
    only_waiting(TWO)
    body = {"thread_id": "resuming", "run_id": None}
    client.post("/api/claims/CLM-1001/start", json=body)
    before = backend_claim(client, "CLM-1001")
    lines = run_dispatch(client, ClaimStub(), resuming={"CLM-1001"})
    assert lines == [refer("CLM-1002")]
    assert backend_claim(client, "CLM-1001") == before
    assert run_claim_ids("run-1") == ["CLM-1002"]


@pytest.mark.parametrize("error", [RATE_LIMIT, TIMEOUT], ids=["rate", "timeout"])
def test_a_rate_limited_claim_carries_on_as_the_same_attempt(client, error):
    only_waiting(TWO)
    model = ClaimStub(raises={"CLM-1001": harness.MODEL_RETRIES + 1}, error=error)
    lines = run_dispatch(client, model)
    assert sorted(lines) == [refer("CLM-1001"), refer("CLM-1002")]
    found = backend_claim(client, "CLM-1001")
    assert (found["status"], found["attempts"]) == ("decided", 0)
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert "error" not in [s["kind"] for s in steps]
    assert names(steps) == ["record_decision"]
    assert saved(client, "CLM-1001").values["decision"]["decision"] == "refer"
    stretches = records(work_times, "CLM-1001")
    assert [s["run_id"] for s in stretches] == ["run-1", "run-1"]
    assert backend_claim(client, "CLM-1002")["status"] == "decided"


@pytest.mark.parametrize("error", [RATE_LIMIT, TIMEOUT], ids=["rate", "timeout"])
def test_a_claim_still_rate_limited_is_left_for_the_next_dispatch(client, error):
    only_waiting(TWO)
    model = ClaimStub(raises={"CLM-1001": 10**6}, error=error)
    began = time.monotonic()
    lines = run_dispatch(client, model)
    assert time.monotonic() - began < 1
    assert model.calls["CLM-1001"] == 3 * (harness.MODEL_RETRIES + 1)
    left = (
        f"CLM-1001  left for the next dispatch: {type(error).__name__}: "
        f"{str(error).splitlines()[0]}"
    )
    assert sorted(lines) == [left, refer("CLM-1002")]
    stopped = backend_claim(client, "CLM-1001")
    assert (stopped["status"], stopped["attempts"]) == ("in_progress", 0)
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert "error" not in [s["kind"] for s in steps]
    assert api.get_run("run-1")["status"] == "finished"

    assert run_dispatch(client, ClaimStub(), "run-2") == [refer("CLM-1001")]
    found = backend_claim(client, "CLM-1001")
    assert (found["thread_id"], found["attempts"]) == (stopped["thread_id"], 0)


def test_any_other_error_leaves_the_claim_and_the_dispatch_goes_on(client):
    only_waiting(TWO)
    open_dispatch(client)

    def work(claim_id, run_id):
        if claim_id == "CLM-1001":
            raise RuntimeError("a bug")
        return claim.work(claim_id, run_id, ClaimStub())

    lines = dispatcher.dispatch("run-1", 3, set(), work)
    assert sorted(lines) == [
        "CLM-1001  left for the next dispatch: RuntimeError: a bug",
        refer("CLM-1002"),
    ]
    assert api.get_run("run-1")["status"] == "finished"


def test_a_failed_claim_is_tried_once_more_in_the_same_dispatch(client):
    only_waiting(TWO)
    model = ClaimStub(failures={"CLM-1001": 1})
    lines = run_dispatch(client, model)
    assert sorted(lines) == [
        "CLM-1001  failed: the agent finished without a decision; back in the queue",
        refer("CLM-1001"),
        refer("CLM-1002"),
    ]
    found = backend_claim(client, "CLM-1001")
    assert (found["status"], found["attempts"]) == ("decided", 1)
    first_message = saved(client, "CLM-1001").values["messages"][0]
    assert first_message.text == "Decide claim CLM-1001."
    assert len(saved(client, "CLM-1001").values["messages"]) == 3


def test_an_error_in_a_claim_run_puts_it_back_for_a_second_try(client):
    only_waiting(TWO)
    model = ClaimStub(raises={"CLM-1001": 1}, error=RuntimeError("a bug"))
    lines = run_dispatch(client, model)
    assert sorted(lines) == [
        "CLM-1001  failed: RuntimeError: a bug; back in the queue",
        refer("CLM-1001"),
        refer("CLM-1002"),
    ]
    found = backend_claim(client, "CLM-1001")
    assert (found["status"], found["attempts"]) == ("decided", 1)


def test_a_claim_that_fails_twice_is_left_for_a_handler(client):
    only_waiting(TWO)
    model = ClaimStub(failures={"CLM-1001": 5})
    lines = run_dispatch(client, model)
    assert model.calls["CLM-1001"] == 2
    assert (
        "CLM-1001  failed: the agent finished without a decision; left for a handler"
        in lines
    )
    found = backend_claim(client, "CLM-1001")
    assert (found["status"], found["attempts"]) == ("left_for_handler", 2)
    assert api.get_run("run-1")["summary"]["left_for_handler"] == ["CLM-1001"]


def test_a_claim_no_longer_waiting_is_reported_and_the_rest_worked(client):
    only_waiting(TWO)
    open_dispatch(client)
    model = ClaimStub()

    def work(claim_id, run_id):
        if claim_id == "CLM-1001":
            body = {"thread_id": "elsewhere", "run_id": None}
            client.post("/api/claims/CLM-1001/start", json=body)
            claim.work("CLM-1001", None, model)
        return claim.work(claim_id, run_id, model)

    lines = dispatcher.dispatch("run-1", 3, set(), work)
    assert sorted(lines) == [
        "CLM-1001  Claim CLM-1001 is decided, not waiting",
        refer("CLM-1002"),
    ]


def test_each_claim_is_a_root_run_tagged_with_its_dispatch(client, recorder):
    only_waiting(TWO)
    run_dispatch(client, ClaimStub())
    sessions = [f"{c}-{backend_claim(client, c)['thread_id']}" for c in TWO]
    assert sorted(recorder.roots) == sessions
    assert recorder.tags == [["run-1"], ["run-1"]]
