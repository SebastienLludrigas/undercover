"""What the Copilot records on a turn, with the handler's sign-in: its steps, a
pause for a confirmation, its finish and its failure, each only on a working
turn of the handler's own."""

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.tests.conftest import AGENT
from backend.tests.test_conversations import (
    MARCUS_SIGN_IN,
    age,
    answer,
    as_copilot,
    finish,
    hold,
    pause,
    start_conversation,
    turns,
    waiting_turn,
)
from backend.tests.test_customers import a_copy

STEP = {
    "kind": "tool_call",
    "content": {
        "call_id": "c-1",
        "tool": "get_claim",
        "kind": "claims",
        "input": "CLM-1010",
        "args": {"claim_id": "CLM-1010"},
    },
}

RECORDS = {
    "a step": ("steps", STEP),
    "a pause": ("pause", {"claim_id": "CLM-1010", "seconds": 1.0}),
    "a finish": (
        "finish",
        {"answer": "Done.", "model_calls": 1, "cost": 0.001, "seconds": 1.0},
    ),
    "a failure": ("failure", {"error": "Boom", "seconds": 1.0}),
}


def working_turn(client):
    """A conversation whose turn works, with CLM-1010 held for a sign-off."""
    hold(client)
    return start_conversation(client).json()


@pytest.mark.parametrize(("what", "body"), RECORDS.values(), ids=RECORDS)
def test_the_copilot_records_on_a_working_turn(client, what, body):
    started = working_turn(client)
    assert as_copilot(client, started["turn_id"], what, body).status_code == 200


def test_a_step_is_kept_on_its_turn(client):
    started = working_turn(client)
    as_copilot(client, started["turn_id"], "steps", STEP)
    [turn] = turns(client, started["conversation_id"])
    [step] = turn["steps"]
    assert (step["kind"], step["content"]) == (STEP["kind"], STEP["content"])


@pytest.mark.parametrize("kind", ["message", "lookup"])
def test_a_step_is_a_tool_call_or_its_result(client, kind):
    started = working_turn(client)
    step = STEP | {"kind": kind}
    assert as_copilot(client, started["turn_id"], "steps", step).status_code == 422


@pytest.mark.parametrize(("what", "body"), RECORDS.values(), ids=RECORDS)
def test_nothing_is_recorded_on_a_turn_that_isnt_working(client, what, body):
    started = working_turn(client)
    finish(client, started["turn_id"])
    response = as_copilot(client, started["turn_id"], what, body)
    assert response.status_code == 409
    assert response.json() == {
        "detail": f"Turn {started['turn_id']} is done, not working"
    }


@pytest.mark.parametrize(("what", "body"), RECORDS.values(), ids=RECORDS)
def test_nothing_is_recorded_on_a_turn_that_reads_as_stopped(client, what, body):
    started = working_turn(client)
    age(started["turn_id"], 21)
    response = as_copilot(client, started["turn_id"], what, body)
    assert response.status_code == 409
    assert response.json() == {
        "detail": f"Turn {started['turn_id']} is stopped, not working"
    }


@pytest.mark.parametrize(("what", "body"), RECORDS.values(), ids=RECORDS)
def test_nothing_is_recorded_on_another_handlers_turn(client, what, body):
    started = working_turn(client)
    turn_id = started["turn_id"]
    response = as_copilot(client, turn_id, what, body, headers=MARCUS_SIGN_IN)
    assert response.status_code == 404
    assert response.json() == {"detail": f"Turn {turn_id} not found"}
    [turn] = turns(client, started["conversation_id"])
    assert (turn["status"], turn["steps"]) == ("working", [])


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize(("what", "body"), RECORDS.values(), ids=RECORDS)
@pytest.mark.parametrize(
    ("headers", "status"), [({}, 401), (AGENT, 403)], ids=["neither", "the key"]
)
def test_the_copilot_records_with_the_handlers_sign_in(what, body, headers, status):
    path = f"/api/copilot/turns/1/{what}"
    assert TestClient(app).post(path, json=body, headers=headers).status_code == status


def test_a_pause_fills_the_card_from_our_records(client):
    started = waiting_turn(client)
    decision = client.get("/api/claims/CLM-1010").json()["decision"]
    [turn] = turns(client, started["conversation_id"])
    assert turn["status"] == "waiting"
    assert turn["confirmation"] == {
        "claim_id": "CLM-1010",
        "customer_name": "Stuart Price",
        "payout": 1350.0,
        "reason": decision["reason"],
        "decided_at": decision["decided_at"],
        "after_step": 0,
    }
    assert turn["confirmation_answer"] is None


def test_a_pause_keeps_the_turns_last_step_before_it(client):
    started = working_turn(client)
    turn_id = started["turn_id"]
    for call_id in ["c-1", "c-2"]:
        content = STEP["content"] | {"call_id": call_id}
        as_copilot(client, turn_id, "steps", STEP | {"content": content})
    pause(client, turn_id)
    [turn] = turns(client, started["conversation_id"])
    assert turn["confirmation"]["after_step"] == turn["steps"][-1]["step_id"]


def test_a_pause_needs_a_claim_held_for_sign_off(client):
    started = working_turn(client)
    response = pause(client, started["turn_id"], "CLM-1001")
    assert response.status_code == 409
    assert response.json() == {
        "detail": "Claim CLM-1001 is waiting, not waiting_for_sign_off"
    }
    [turn] = turns(client, started["conversation_id"])
    assert (turn["status"], turn["confirmation"]) == ("working", None)


def test_a_pause_on_an_evaluations_copy_is_refused(client):
    copy = a_copy(client)
    started = start_conversation(client).json()
    response = pause(client, started["turn_id"], copy["claim_id"])
    assert response.status_code == 409


def test_a_finish_keeps_the_answer_and_adds_the_seconds_to_the_pauses(client):
    started = waiting_turn(client)
    assert answer(client, started["turn_id"]).status_code == 202
    assert finish(client, started["turn_id"], seconds=3.0).status_code == 200
    [turn] = turns(client, started["conversation_id"])
    assert turn["status"] == "done"
    assert (turn["answer"], turn["model_calls"], turn["cost"]) == ("Done.", 2, 0.002)
    assert turn["seconds"] == 5.0
    assert turn["finished_at"] is not None


def test_a_failure_keeps_the_error_and_adds_the_seconds(client):
    started = waiting_turn(client)
    assert answer(client, started["turn_id"]).status_code == 202
    body = {"error": "The model failed", "seconds": 1.5}
    assert as_copilot(client, started["turn_id"], "failure", body).status_code == 200
    [turn] = turns(client, started["conversation_id"])
    assert (turn["status"], turn["error"], turn["seconds"]) == (
        "failed",
        "The model failed",
        3.5,
    )
