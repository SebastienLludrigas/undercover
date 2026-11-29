import json
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, update

from backend import runs as runs_module
from backend.db import engine
from backend.main import app
from backend.tables import configuration_versions, proposals, rounds, run_claims, runs
from backend.tests.conftest import AGENT, DANA, signed_in_as
from backend.tests.test_agent_service import answering, answers, raising
from backend.tests.test_rounds import CHANGE, improver
from backend.tests.test_runs import running_dispatch
from backend.tests.test_workflow import held, sign_off

NOT_RUNNING = "The agent's service isn't running."
NOT_IN_TIME = (
    "The agent didn't answer in time. Reload the page to see whether it started."
)
QUIET = "The agent stopped answering"
TINY_EVALUATION = {"n": 2, "eval_set": "evaluation", "tiny": True}


def start_dispatch(client, n=3):
    return client.post("/api/dispatches", json={"n": n})


def start_evaluation(client):
    return client.post("/api/evaluations", json=TINY_EVALUATION)


def start_round(client):
    return client.post("/api/rounds")


def decide_proposal(client, round_id, proposal_id, decision="approve", reason=""):
    path = f"/api/rounds/{round_id}/proposals/{proposal_id}/decision"
    return client.post(path, json={"decision": decision, "reason": reason})


def waiting_round(client):
    """Start a round and record a change it waits on; return the round's id and
    the proposal's."""
    round_id = start_round(client).json()["round_id"]
    proposed = improver(client, "POST", "/proposals", round_id, json=CHANGE).json()
    return round_id, proposed["proposal_id"]


def round_evaluation(client, round_id, run_id="eval-1"):
    """Open one of a round's evaluations, as the improver does."""
    body = {
        "run_id": run_id,
        "n": 2,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "eval_set": "evaluation",
        "tiny": True,
        "version": 1,
        "round_id": round_id,
    }
    assert client.post("/api/runs/evaluations", json=body).is_success


def run(run_id):
    with engine().connect() as db:
        query = select(runs).where(runs.c.run_id == run_id)
        return dict(db.execute(query).mappings().one())


def found_round(round_id):
    with engine().connect() as db:
        query = select(rounds).where(rounds.c.round_id == round_id)
        return dict(db.execute(query).mappings().one())


def proposal(proposal_id):
    with engine().connect() as db:
        query = select(proposals).where(proposals.c.proposal_id == proposal_id)
        return dict(db.execute(query).mappings().one())


def versions():
    with engine().connect() as db:
        query = select(configuration_versions.c.version)
        return list(db.scalars(query.order_by(configuration_versions.c.version)))


def latest_run():
    with engine().connect() as db:
        query = select(runs).order_by(runs.c.run_no.desc()).limit(1)
        return dict(db.execute(query).mappings().one())


def gone_quiet(table, key, value):
    """Make the app last hear about some work six minutes ago."""
    heard = (datetime.now(UTC) - timedelta(minutes=6)).isoformat(timespec="seconds")
    with engine().begin() as db:
        db.execute(update(table).where(key == value).values(heard_at=heard))


def finding(read):
    """An agent that reads, through a fresh connection, what the payload names,
    when it's asked, and accepts. Returns what it read."""
    seen = []

    def agent(request):
        payload = json.loads(request.content)
        seen.append((payload, read(payload)))
        return httpx.Response(200, json={"accepted": True})

    return agent, seen


def test_a_dispatch_is_running_on_the_current_version_when_the_agent_is_asked(
    client, monkeypatch
):
    agent, seen = finding(lambda payload: run(payload["run_id"])["status"])
    answers(monkeypatch, agent)
    started = start_dispatch(client, 4)
    assert started.status_code == 202
    run_id = started.json()["run_id"]
    assert started.json() == {"run_id": run_id}
    assert seen == [({"operation": "work_run", "run_id": run_id}, "running")]
    made = run(run_id)
    assert {k: made[k] for k in ["kind", "n", "model", "reasoning_effort"]} == {
        "kind": "dispatch",
        "n": 4,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
    }
    assert (made["version"], made["round_id"]) == (1, None)
    assert made["heard_at"] == made["started_at"]


def test_a_run_takes_the_model_in_model_name(client, monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    run_id = start_dispatch(client).json()["run_id"]
    made = run(run_id)
    assert (made["model"], made["reasoning_effort"]) == ("openrouter/free", "default")


def copies(run_id):
    with engine().connect() as db:
        query = select(func.count()).where(run_claims.c.run_id == run_id)
        return db.scalar(query)


def test_an_evaluation_has_its_copies_when_the_agent_is_asked(client, monkeypatch):
    agent, seen = finding(
        lambda payload: (run(payload["run_id"])["status"], copies(payload["run_id"]))
    )
    answers(monkeypatch, agent)
    started = start_evaluation(client)
    assert started.status_code == 202
    run_id = started.json()["run_id"]
    assert seen == [({"operation": "work_run", "run_id": run_id}, ("running", 5))]
    made = run(run_id)
    assert (made["kind"], made["eval_set"], made["tiny"]) == (
        "evaluation",
        "evaluation",
        True,
    )
    assert made["round_id"] is None


def test_a_round_is_open_when_the_agent_is_asked(client, monkeypatch):
    agent, seen = finding(lambda payload: found_round(payload["round_id"])["status"])
    answers(monkeypatch, agent)
    started = start_round(client)
    assert started.status_code == 202
    round_id = started.json()["round_id"]
    assert started.json() == {"round_id": round_id}
    assert seen == [({"operation": "work_round", "round_id": round_id}, "open")]
    made = found_round(round_id)
    assert (made["started_by"], made["stage"]) == (
        "Dana Whitfield",
        "first_evaluations",
    )
    assert made["heard_at"] == made["started_at"]


def test_a_review_is_recorded_when_the_agent_is_asked_to_carry_the_round_on(
    client, monkeypatch
):
    round_id, proposal_id = waiting_round(client)
    agent, seen = finding(lambda payload: proposal(payload["proposal_id"])["status"])
    answers(monkeypatch, agent)
    decided = decide_proposal(client, round_id, proposal_id)
    assert (decided.status_code, decided.json()) == (202, {"round_id": round_id})
    payload = {
        "operation": "carry_round_on",
        "round_id": round_id,
        "proposal_id": proposal_id,
    }
    assert seen == [(payload, "approved")]
    made = found_round(round_id)
    assert (made["stage"], made["version"]) == ("improving", 2)
    assert proposal(proposal_id)["decided_by"] == "Dana Whitfield"


GOING = {
    "a dispatch": (start_dispatch, "A dispatch is running"),
    "an evaluation": (start_evaluation, "An evaluation is running"),
    "a working round": (start_round, "Round 1 is running"),
}


@pytest.mark.parametrize(("going", "refusal"), GOING.values(), ids=GOING.keys())
def test_a_start_is_refused_while_other_work_is_going(client, going, refusal):
    assert going(client).status_code == 202
    for start in [start_dispatch, start_evaluation, start_round]:
        refused = start(client)
        assert (refused.status_code, refused.json()) == (409, {"detail": refusal})
    with engine().connect() as db:
        made = [
            db.execute(select(func.count()).select_from(t)).scalar_one()
            for t in (runs, rounds)
        ]
    assert sum(made) == 1


def test_a_dispatch_starts_while_a_round_waits_for_a_handler(client):
    round_id, proposal_id = waiting_round(client)
    assert start_dispatch(client).status_code == 202
    refused = decide_proposal(client, round_id, proposal_id)
    assert refused.json() == {"detail": "A dispatch is running"}
    assert proposal(proposal_id)["status"] == "waiting"


def test_a_round_cant_start_while_another_waits_for_a_handler(client):
    waiting_round(client)
    refused = start_round(client)
    assert (refused.status_code, refused.json()) == (409, {"detail": "Round 1 is open"})


def test_two_dispatches_started_at_once_make_one_run(client, monkeypatch):
    def slow(request):
        time.sleep(0.5)
        return httpx.Response(200, json={"accepted": True})

    create_dispatch = runs_module.create_dispatch

    def slow_to_create(*args):
        time.sleep(0.2)
        create_dispatch(*args)

    answers(monkeypatch, slow)
    monkeypatch.setattr(runs_module, "create_dispatch", slow_to_create)
    together = threading.Barrier(2)
    answered = []

    def start():
        handler = TestClient(app, headers=signed_in_as(DANA) | AGENT)
        together.wait()
        answered.append(start_dispatch(handler).status_code)

    threads = [threading.Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(answered) == [202, 409]
    with engine().connect() as db:
        assert db.scalar(select(func.count()).select_from(runs)) == 1


def test_a_start_stops_a_dispatch_gone_quiet_and_goes_ahead(client):
    first = start_dispatch(client).json()["run_id"]
    gone_quiet(runs, runs.c.run_id, first)
    assert start_dispatch(client).status_code == 202
    stopped = run(first)
    assert (stopped["status"], stopped["stop_reason"]) == ("stopped", QUIET)


def test_a_start_stops_a_working_round_gone_quiet_with_its_evaluation(client):
    round_id = start_round(client).json()["round_id"]
    round_evaluation(client, round_id)
    gone_quiet(rounds, rounds.c.round_id, round_id)
    assert start_dispatch(client).status_code == 202
    stopped = found_round(round_id)
    assert (stopped["status"], stopped["stop_reason"]) == ("stopped", QUIET)
    assert stopped["stopped_by"] is None
    evaluation = run("eval-1")
    assert (evaluation["status"], evaluation["stop_reason"]) == ("stopped", QUIET)


def test_a_rounds_quiet_evaluation_keeps_running_while_its_round_is_heard(client):
    round_id = start_round(client).json()["round_id"]
    round_evaluation(client, round_id)
    gone_quiet(runs, runs.c.run_id, "eval-1")
    refused = start_dispatch(client)
    assert refused.json() == {"detail": "Round 1 is running"}
    assert run("eval-1")["status"] == "running"


def test_a_round_waiting_for_a_handler_isnt_stopped_however_quiet(client):
    round_id, _ = waiting_round(client)
    gone_quiet(rounds, rounds.c.round_id, round_id)
    assert start_dispatch(client).status_code == 202
    assert found_round(round_id)["status"] == "open"


NOT_TAKEN = {
    "not reached": (
        raising(httpx.ConnectError("Connection refused")),
        (503, NOT_RUNNING),
    ),
    "refused": (
        answering(200, json={"refused": "Run abc isn't running"}),
        (409, "Run abc isn't running"),
    ),
    "an error answer": (
        answering(500, json={"error": "timed out"}),
        (502, "The agent couldn't take the work: timed out"),
    ),
}


@pytest.mark.parametrize(
    ("answer", "expected"), NOT_TAKEN.values(), ids=NOT_TAKEN.keys()
)
@pytest.mark.parametrize("start", [start_dispatch, start_evaluation])
def test_a_run_the_agent_didnt_take_is_stopped_with_the_answer(
    client, monkeypatch, start, answer, expected
):
    answers(monkeypatch, answer)
    response = start(client)
    status, detail = expected
    assert (response.status_code, response.json()) == (status, {"detail": detail})
    stopped = latest_run()
    assert (stopped["status"], stopped["stop_reason"]) == ("stopped", detail)
    answers(monkeypatch, answering(200, json={"accepted": True}))
    assert start(client).status_code == 202


@pytest.mark.parametrize(
    ("answer", "expected"), NOT_TAKEN.values(), ids=NOT_TAKEN.keys()
)
def test_a_round_the_agent_didnt_take_is_stopped_with_the_answer(
    client, monkeypatch, answer, expected
):
    answers(monkeypatch, answer)
    response = start_round(client)
    status, detail = expected
    assert (response.status_code, response.json()) == (status, {"detail": detail})
    with engine().connect() as db:
        stopped = dict(db.execute(select(rounds)).mappings().one())
    assert (stopped["status"], stopped["stop_reason"]) == ("stopped", detail)


@pytest.mark.parametrize(
    ("answer", "expected"), NOT_TAKEN.values(), ids=NOT_TAKEN.keys()
)
def test_a_review_the_agent_didnt_take_is_cleared(
    client, monkeypatch, answer, expected
):
    round_id, proposal_id = waiting_round(client)
    answers(monkeypatch, answer)
    response = decide_proposal(client, round_id, proposal_id)
    status, detail = expected
    assert (response.status_code, response.json()) == (status, {"detail": detail})
    cleared = proposal(proposal_id)
    assert (cleared["status"], cleared["decided_by"], cleared["decided_at"]) == (
        "waiting",
        None,
        None,
    )
    waiting = found_round(round_id)
    assert (waiting["stage"], waiting["version"], waiting["reason"]) == (
        "waiting_for_change",
        None,
        None,
    )
    assert versions() == [1]
    answers(monkeypatch, answering(200, json={"accepted": True}))
    assert decide_proposal(client, round_id, proposal_id).status_code == 202
    assert versions() == [1, 2]


def test_a_rejection_the_agent_didnt_take_is_cleared(client, monkeypatch):
    round_id, proposal_id = waiting_round(client)
    answers(monkeypatch, raising(httpx.ConnectError("Connection refused")))
    decide_proposal(client, round_id, proposal_id, "reject", "Not that.")
    cleared = proposal(proposal_id)
    assert (cleared["status"], cleared["rejection"]) == ("waiting", None)


def test_a_start_that_timed_out_leaves_the_dispatch_running_until_quiet(
    client, monkeypatch
):
    answers(monkeypatch, raising(httpx.ReadTimeout("timed out")))
    response = start_dispatch(client)
    assert (response.status_code, response.json()) == (504, {"detail": NOT_IN_TIME})
    first = latest_run()
    assert (first["status"], first["stop_reason"]) == ("running", None)
    answers(monkeypatch, answering(200, json={"accepted": True}))
    assert start_dispatch(client).json() == {"detail": "A dispatch is running"}
    gone_quiet(runs, runs.c.run_id, first["run_id"])
    assert start_dispatch(client).status_code == 202


@pytest.fixture
def connections():
    """Count the database connections held at once, and keep the most."""
    held = {"now": 0, "most": 0}

    def checkout(*_):
        held["now"] += 1
        held["most"] = max(held["most"], held["now"])

    def checkin(*_):
        held["now"] -= 1

    event.listen(engine(), "checkout", checkout)
    event.listen(engine(), "checkin", checkin)
    yield held
    event.remove(engine(), "checkout", checkout)
    event.remove(engine(), "checkin", checkin)


def test_a_dispatch_holds_one_connection_at_once(client, connections):
    assert start_dispatch(client).status_code == 202
    assert connections["most"] == 1


def test_a_review_holds_one_connection_at_once(client, connections):
    round_id, proposal_id = waiting_round(client)
    connections["most"] = 0
    assert decide_proposal(client, round_id, proposal_id).status_code == 202
    assert connections["most"] == 1


@pytest.mark.parametrize("answer", ["sign_off", "send_back"])
def test_a_handlers_answer_holds_one_connection_at_once(client, connections, answer):
    running_dispatch(client)
    held(client)
    connections["most"] = 0
    if answer == "sign_off":
        response = sign_off(client, "CLM-1010")
    else:
        response = client.post("/api/claims/CLM-1010/send-back", json={"note": "No."})
    assert response.status_code == 200
    assert connections["most"] == 1


def test_a_handler_stopping_a_round_stops_its_evaluation(client):
    round_id = start_round(client).json()["round_id"]
    round_evaluation(client, round_id)
    client.post(f"/api/rounds/{round_id}/stop")
    stopped = run("eval-1")
    assert (stopped["status"], stopped["stop_reason"]) == (
        "stopped",
        "Stopped by Dana Whitfield",
    )
    finished = client.post("/api/runs/eval-1/finish")
    assert (finished.status_code, finished.json()["status"]) == (200, "stopped")
    assert found_round(round_id)["stopped_by"] == "Dana Whitfield"
