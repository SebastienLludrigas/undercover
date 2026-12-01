"""The handlers' conversations with the Copilot: each message is a turn the app
records and hands to the Copilot with the handler's sign-in, one turn at a time
in a conversation, and each conversation is its own handler's alone."""

import json
import logging
import re
import threading
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from backend import copilot_service
from backend.db import engine, first_row
from backend.main import app
from backend.seed import seed
from backend.tables import conversations, copilot_turns, metadata
from backend.tests.conftest import DANA, MARCUS, copilot_client, decide, signed_in_as
from backend.tests.test_runs import running_dispatch
from backend.tests.test_sign_offs import send_back
from backend.tests.test_workflow import sign_off, start

QUESTION = "What needs me today?"
DANA_SIGN_IN = signed_in_as(DANA)
TOKEN = DANA_SIGN_IN["Authorization"].removeprefix("Bearer ")
MARCUS_SIGN_IN = signed_in_as(MARCUS)


def start_conversation(client, message=QUESTION, headers=DANA_SIGN_IN):
    body = {"message": message}
    return client.post("/api/copilot/conversations", json=body, headers=headers)


def send(client, conversation_id, message="And after that?", headers=DANA_SIGN_IN):
    path = f"/api/copilot/conversations/{conversation_id}/turns"
    return client.post(path, json={"message": message}, headers=headers)


def conversation(client, conversation_id, headers=DANA_SIGN_IN):
    path = f"/api/copilot/conversations/{conversation_id}"
    return client.get(path, headers=headers)


def turns(client, conversation_id):
    return conversation(client, conversation_id).json()["turns"]


def as_copilot(client, turn_id, what, body, headers=DANA_SIGN_IN):
    """Record something on a turn, as the Copilot does, with the sign-in."""
    path = f"/api/copilot/turns/{turn_id}/{what}"
    return client.post(path, json=body, headers=headers)


def finish(client, turn_id, seconds=3.0):
    body = {"answer": "Done.", "model_calls": 2, "cost": 0.002, "seconds": seconds}
    return as_copilot(client, turn_id, "finish", body)


def fail(client, turn_id):
    return as_copilot(client, turn_id, "failure", {"error": "Boom", "seconds": 1.0})


def pause(client, turn_id, claim_id="CLM-1010", seconds=2.0):
    body = {"claim_id": claim_id, "seconds": seconds}
    return as_copilot(client, turn_id, "pause", body)


def answer(client, turn_id, said="sign_off", headers=DANA_SIGN_IN):
    path = f"/api/copilot/turns/{turn_id}/answer"
    return client.post(path, json={"answer": said}, headers=headers)


def hold(client, claim_id="CLM-1010", payout=1350.0):
    """Hold a payout for a sign-off in a running dispatch, as the agent does."""
    if client.get("/api/runs/run-1").status_code == 404:
        running_dispatch(client)
    start(client, claim_id)
    decide(client, claim_id, payout=payout)


def waiting_turn(client):
    """A conversation whose turn waits on a confirmation for CLM-1010's payout
    of $1,350.00, and its ids."""
    hold(client)
    started = start_conversation(client, "Sign off CLM-1010").json()
    assert pause(client, started["turn_id"]).status_code == 200
    return started


def age(turn_id, minutes):
    """Move a turn's working_since `minutes` further back, as time passing does."""
    found = select(copilot_turns.c.working_since).where(
        copilot_turns.c.turn_id == turn_id
    )
    with engine().begin() as db:
        since = datetime.fromisoformat(db.execute(found).scalar_one())
        then = since - timedelta(minutes=minutes)
        db.execute(
            update(copilot_turns)
            .where(copilot_turns.c.turn_id == turn_id)
            .values(working_since=then.isoformat(timespec="seconds"))
        )


def test_starting_a_conversation_hands_its_first_turn_over(client, monkeypatch):
    seen = []

    def copilot(request):
        payload = json.loads(request.content)
        found = select(copilot_turns).where(
            copilot_turns.c.turn_id == payload["turn_id"]
        )
        with engine().connect() as db:
            seen.append((payload, first_row(db, found)))
        return httpx.Response(200, json={"accepted": True})

    monkeypatch.setattr(copilot_service, "client", copilot_client(copilot))
    response = start_conversation(client)
    assert response.status_code == 202
    started = response.json()
    assert re.fullmatch(r"[A-Za-z0-9-]{33,100}", started["conversation_id"])
    [(payload, turn)] = seen
    assert payload == {
        "operation": "turn",
        "conversation_id": started["conversation_id"],
        "turn_id": started["turn_id"],
        "message": QUESTION,
        "sign_in": TOKEN,
    }
    assert turn["status"] == "working"
    found = conversation(client, started["conversation_id"]).json()
    assert found["title"] == QUESTION
    [turn] = found["turns"]
    assert (turn["turn_id"], turn["status"]) == (started["turn_id"], "working")


def test_a_long_first_question_titles_its_conversation_in_80_characters(client):
    message = "Why " * 40
    started = start_conversation(client, message).json()
    title = conversation(client, started["conversation_id"]).json()["title"]
    assert title == message[:80]


def test_a_message_adds_a_turn(client, copilot_calls):
    started = start_conversation(client).json()
    assert finish(client, started["turn_id"]).status_code == 200
    response = send(client, started["conversation_id"])
    assert response.status_code == 202
    second = response.json()
    assert second["conversation_id"] == started["conversation_id"]
    assert copilot_calls[-1] == {
        "operation": "turn",
        "conversation_id": started["conversation_id"],
        "turn_id": second["turn_id"],
        "message": "And after that?",
        "sign_in": TOKEN,
    }
    found = turns(client, started["conversation_id"])
    assert [turn["status"] for turn in found] == ["done", "working"]
    assert found[0]["answer"] == "Done."


def test_a_message_waits_while_a_turn_works(client, copilot_calls):
    started = start_conversation(client).json()
    response = send(client, started["conversation_id"])
    assert response.status_code == 409
    assert response.json() == {
        "detail": "The Copilot is still working on your last message"
    }
    assert len(copilot_calls) == 1


def test_a_message_waits_while_a_confirmation_does(client):
    started = waiting_turn(client)
    response = send(client, started["conversation_id"])
    assert response.status_code == 409
    assert response.json() == {"detail": "Answer the confirmation first"}


@pytest.mark.parametrize("ended", [finish, fail], ids=["done", "failed"])
def test_a_message_goes_ahead_after_a_turn_ends(client, ended):
    started = start_conversation(client).json()
    assert ended(client, started["turn_id"]).status_code == 200
    assert send(client, started["conversation_id"]).status_code == 202


def test_a_turn_working_for_20_minutes_reads_as_stopped(client):
    started = start_conversation(client).json()
    age(started["turn_id"], 21)
    [turn] = turns(client, started["conversation_id"])
    assert turn["status"] == "stopped"
    assert send(client, started["conversation_id"]).status_code == 202


def test_a_turn_working_for_19_minutes_after_its_answer_still_works(client):
    started = waiting_turn(client)
    age(started["turn_id"], 21)
    assert answer(client, started["turn_id"]).status_code == 202
    age(started["turn_id"], 19)
    [turn] = turns(client, started["conversation_id"])
    assert turn["status"] == "working"


def test_a_turn_waiting_for_days_still_waits(client):
    started = waiting_turn(client)
    age(started["turn_id"], 60 * 48)
    [turn] = turns(client, started["conversation_id"])
    assert turn["status"] == "waiting"


@pytest.mark.parametrize("message", ["", "   ", "x" * 4001])
def test_a_message_is_1_to_4000_characters(client, message):
    assert start_conversation(client, message).status_code == 422
    started = start_conversation(client).json()
    finish(client, started["turn_id"])
    assert send(client, started["conversation_id"], message).status_code == 422


def test_two_messages_at_once_make_one_turn(client):
    started = start_conversation(client).json()
    finish(client, started["turn_id"])
    together = threading.Barrier(2)
    answers = []

    def message():
        handler = TestClient(app)
        together.wait()
        answers.append(send(handler, started["conversation_id"]).status_code)

    threads = [threading.Thread(target=message) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(answers) == [202, 409]
    assert len(turns(client, started["conversation_id"])) == 2


def test_the_handlers_conversations_newest_first(client):
    first = start_conversation(client, "First?").json()
    second = start_conversation(client, "Second?").json()
    start_conversation(client, "Marcus's?", headers=MARCUS_SIGN_IN)
    listed = client.get("/api/copilot/conversations", headers=DANA_SIGN_IN).json()
    assert [(each["conversation_id"], each["title"]) for each in listed] == [
        (second["conversation_id"], "Second?"),
        (first["conversation_id"], "First?"),
    ]


def test_a_conversation_is_its_handlers_alone(client, copilot_calls):
    started = waiting_turn(client)
    conversation_id, turn_id = started["conversation_id"], started["turn_id"]
    for response in [
        conversation(client, conversation_id, headers=MARCUS_SIGN_IN),
        send(client, conversation_id, headers=MARCUS_SIGN_IN),
        answer(client, turn_id, headers=MARCUS_SIGN_IN),
    ]:
        assert response.status_code == 404
    assert len(copilot_calls) == 1
    assert [turn["status"] for turn in turns(client, conversation_id)] == ["waiting"]


@pytest.mark.usefixtures("client")
def test_the_conversations_need_a_sign_in():
    assert TestClient(app).get("/api/copilot/conversations").status_code == 401


def test_the_turns_and_steps_keep_their_order_within_a_second(client):
    started = start_conversation(client).json()
    turn_id = started["turn_id"]
    for number in range(5):
        step = {"kind": "tool_call", "content": {"call_id": str(number)}}
        assert as_copilot(client, turn_id, "steps", step).status_code == 200
    finish(client, turn_id)
    second = send(client, started["conversation_id"]).json()
    found = turns(client, started["conversation_id"])
    assert [turn["turn_id"] for turn in found] == [turn_id, second["turn_id"]]
    calls = [step["content"]["call_id"] for step in found[0]["steps"]]
    assert calls == ["0", "1", "2", "3", "4"]


def test_seeding_empties_the_conversations(client):
    start_conversation(client)
    seed(engine())
    with engine().connect() as db:
        assert db.scalar(select(func.count()).select_from(conversations)) == 0
        assert db.scalar(select(func.count()).select_from(copilot_turns)) == 0


def test_the_sign_in_is_kept_nowhere(client, caplog):
    caplog.set_level(logging.DEBUG)
    started = waiting_turn(client)
    turn_id = started["turn_id"]
    step = {"kind": "tool_call", "content": {"call_id": "c-1", "tool": "get_claim"}}
    as_copilot(client, turn_id, "steps", step)
    assert answer(client, turn_id).status_code == 202
    assert finish(client, turn_id).status_code == 200
    with engine().connect() as db:
        for table in metadata.sorted_tables:
            for row in db.execute(select(table)):
                assert TOKEN not in str(tuple(row)), table.name
    assert TOKEN not in caplog.text


# The answer to a confirmation


def test_an_answer_carries_the_conversation_on(client, copilot_calls):
    started = waiting_turn(client)
    assert answer(client, started["turn_id"]).status_code == 202
    assert copilot_calls[-1] == {
        "operation": "answer",
        "conversation_id": started["conversation_id"],
        "turn_id": started["turn_id"],
        "answer": "sign_off",
        "changed": False,
        "sign_in": TOKEN,
    }
    [turn] = turns(client, started["conversation_id"])
    assert (turn["status"], turn["confirmation_answer"]) == ("working", "sign_off")
    assert turn["canceled_because"] is None


def test_a_cancel_is_carried_on_the_same_way(client, copilot_calls):
    started = waiting_turn(client)
    assert answer(client, started["turn_id"], "cancel").status_code == 202
    assert copilot_calls[-1]["answer"] == "cancel"
    assert copilot_calls[-1]["changed"] is False


def test_an_answer_needs_a_turn_waiting(client, copilot_calls):
    started = start_conversation(client).json()
    response = answer(client, started["turn_id"])
    assert response.status_code == 409
    assert response.json() == {
        "detail": f"Turn {started['turn_id']} isn't waiting for a confirmation"
    }
    assert len(copilot_calls) == 1


def test_an_answer_is_sign_off_or_cancel(client):
    started = waiting_turn(client)
    assert answer(client, started["turn_id"], "maybe").status_code == 422


def test_a_card_is_answered_once(client, copilot_calls):
    started = waiting_turn(client)
    assert answer(client, started["turn_id"], "cancel").status_code == 202
    assert answer(client, started["turn_id"]).status_code == 409
    assert [call["operation"] for call in copilot_calls] == ["turn", "answer"]


def test_two_answers_at_once_are_taken_once(client, copilot_calls):
    started = waiting_turn(client)
    together = threading.Barrier(2)
    answers = []

    def press():
        handler = TestClient(app)
        together.wait()
        answers.append(answer(handler, started["turn_id"]).status_code)

    threads = [threading.Thread(target=press) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(answers) == [202, 409]
    assert [call["operation"] for call in copilot_calls] == ["turn", "answer"]


def test_a_stale_tab_cant_answer_a_newer_card(client, copilot_calls):
    first = waiting_turn(client)
    assert answer(client, first["turn_id"], "cancel").status_code == 202
    finish(client, first["turn_id"])
    second = send(client, first["conversation_id"], "Sign off CLM-1010").json()
    assert pause(client, second["turn_id"]).status_code == 200
    assert answer(client, first["turn_id"]).status_code == 409
    assert copilot_calls[-1]["operation"] == "turn"
    claim = client.get("/api/claims/CLM-1010").json()
    assert claim["status"] == "waiting_for_sign_off"


CHANGED = "The claim changed since the card was shown"


def test_a_sign_off_on_a_claim_decided_again_is_a_cancel(client, copilot_calls):
    started = waiting_turn(client)
    assert send_back(client, "CLM-1010", headers=DANA_SIGN_IN).status_code == 200
    client.post("/api/claims/CLM-1010/take", json={"run_id": "run-1"})
    decide(client, "CLM-1010", payout=1350.0, reason="Another reason.")
    assert answer(client, started["turn_id"]).status_code == 202
    assert (copilot_calls[-1]["answer"], copilot_calls[-1]["changed"]) == (
        "cancel",
        True,
    )
    [turn] = turns(client, started["conversation_id"])
    assert (turn["confirmation_answer"], turn["canceled_because"]) == (
        "cancel",
        CHANGED,
    )
    claim = client.get("/api/claims/CLM-1010").json()
    assert claim["payment"] is None
    finish(client, started["turn_id"])
    assert send(client, started["conversation_id"]).status_code == 202


def test_a_sign_off_on_a_claim_signed_off_elsewhere_is_a_cancel(client, copilot_calls):
    started = waiting_turn(client)
    assert sign_off(client, "CLM-1010", headers=DANA_SIGN_IN).status_code == 200
    assert answer(client, started["turn_id"]).status_code == 202
    assert copilot_calls[-1]["changed"] is True


def test_a_cancel_on_a_changed_claim_is_a_plain_cancel(client, copilot_calls):
    started = waiting_turn(client)
    assert sign_off(client, "CLM-1010", headers=DANA_SIGN_IN).status_code == 200
    assert answer(client, started["turn_id"], "cancel").status_code == 202
    assert copilot_calls[-1]["changed"] is False
    [turn] = turns(client, started["conversation_id"])
    assert turn["canceled_because"] is None
