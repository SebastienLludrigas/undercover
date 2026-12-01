"""The Copilot's memory of each handler: the lookup at a turn's start, as a card,
with its notes in that turn's system prompt only, and the turn's message and
answer saved once it ends."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig

from agent import harness
from agent.copilot import tools as copilot_tools
from agent.copilot.tests.conftest import (
    answer_card,
    carry_on,
    follow_up,
    steps,
    take,
    turns,
)
from agent.tests.stand_in_memory import StandInMemory
from agent.tests.test_claim import call
from agent.tests.test_memory import DENIED, UNREACHABLE
from backend.tests.conftest import MARCUS
from backend.tests.test_conversations import hold

ANSWER = AIMessage("Here's what I found.")

NOTES = [
    ("/handlers/HND-01/preferences/", "Dana likes payouts in a table."),
    ("/handlers/HND-01/facts/", "Dana reviews the travel claims."),
    ("/handlers/HND-02/facts/", "Marcus works the baggage claims."),
]

MEMORY_ID = "copilot-memory-stand-in"


@pytest.fixture
def memory(monkeypatch):
    """Turn the Copilot's memory on, with the stand-in in place of AgentCore
    Memory, holding the handlers' notes."""
    found = StandInMemory(NOTES)

    def agentcore(**settings):
        found.built.append(settings)
        return found

    monkeypatch.setenv("UNDERCOVER_COPILOT_MEMORY_ID", MEMORY_ID)
    monkeypatch.setattr(harness, "AgentCoreMemoryStore", agentcore)
    return found


def test_a_turns_first_card_is_the_memory_lookup_with_what_it_found(
    client, model, memory
):
    model(ANSWER)
    started = take(client, "What's on my plate?")
    called, result = steps(client, started)[:2]
    assert (called["tool"], called["kind"], called["input"]) == (
        "search_memory",
        "memory",
        "What's on my plate?",
    )
    assert result["status"] == "done"
    assert "Dana likes payouts in a table." in result["content"]
    assert "Marcus" not in result["content"]
    assert memory.searches == [(("handlers", "HND-01"), "What's on my plate?", 5)]
    assert memory.built[0]["memory_id"] == MEMORY_ID


def test_the_notes_reach_the_system_prompt_and_not_the_saved_messages(
    client, model, memory
):
    stub = model(ANSWER)
    started = take(client, "What's on my plate?")
    assert "Dana likes payouts in a table." in stub.prompts[0][0].text
    saver = harness.memory()
    config: RunnableConfig = {"configurable": {"thread_id": started["conversation_id"]}}
    for checkpoint in saver.list(config):
        assert "Dana likes payouts" not in str(
            checkpoint.checkpoint["channel_values"].get("messages", [])
        )


def test_after_a_turn_its_message_and_answer_are_saved_as_two_events(
    client, model, memory
):
    model(call("get_claim", claim_id="CLM-1001"), ANSWER)
    started = take(client, "What's CLM-1001?")
    conversation_id = started["conversation_id"]
    assert memory.events == [
        ("HND-01", conversation_id, HumanMessage("What's CLM-1001?")),
        ("HND-01", conversation_id, AIMessage(ANSWER.text)),
    ]
    for _, _, message in memory.events:
        assert not getattr(message, "tool_calls", [])
        assert started["sign_in"] not in repr(message)


def test_a_paused_turn_saves_once_after_its_answer(client, model, memory, unheard):
    hold(client)
    model(call("sign_off_claim", claim_id="CLM-1010"))
    started = take(client, "Sign off CLM-1010.")
    assert memory.events == []
    model(AIMessage("Signed off."))
    carry_on(started, answer_card(client, started, "sign_off"))
    assert [message.text for _, _, message in memory.events] == [
        "Sign off CLM-1010.",
        "Signed off.",
    ]


def test_a_cancelled_turn_saves_its_message_and_the_codes_reply(
    client, model, memory, unheard
):
    hold(client)
    model(call("sign_off_claim", claim_id="CLM-1010"))
    started = take(client, "Sign off CLM-1010.")
    carry_on(started, answer_card(client, started, "cancel"))
    assert [message.text for _, _, message in memory.events] == [
        "Sign off CLM-1010.",
        "I haven't signed off CLM-1010. What would you like to do instead?",
    ]


def test_the_success_criteria_turn_saves_the_codes_table(
    client, unheard, model, memory, monkeypatch
):
    monkeypatch.setattr(copilot_tools, "WAIT_SECONDS", 0)
    model(call("check_success_criteria"))
    started = take(client, "Are we meeting the success criteria?")
    answer = turns(client, started)[-1]["answer"]
    assert answer.startswith("| Criterion |")
    assert memory.events[-1][2].text == answer


def test_a_second_turn_looks_up_and_saves_its_own_message(client, model, memory):
    model(AIMessage("First answer."))
    started = take(client, "First question?")
    model(AIMessage("Second answer."))
    follow_up(client, started, "Second question?")
    assert [query for _, query, _ in memory.searches] == [
        "First question?",
        "Second question?",
    ]
    assert [message.text for _, _, message in memory.events] == [
        "First question?",
        "First answer.",
        "Second question?",
        "Second answer.",
    ]


def test_marcus_finds_none_of_danas_notes(client, model, memory):
    stub = model(ANSWER)
    started = take(client, "What's on my plate?", MARCUS)
    [_, result] = steps(client, started)[:2]
    assert "Marcus works the baggage claims." in result["content"]
    assert "Dana" not in result["content"]
    assert "Dana likes" not in stub.prompts[0][0].text


def test_an_agentcore_error_on_the_lookup_is_a_refused_card_and_the_turn_goes_on(
    client, model, memory, caplog
):
    memory.error = UNREACHABLE
    stub = model(ANSWER)
    started = take(client, "What's on my plate?")
    [_, result] = steps(client, started)[:2]
    assert result["status"] == "refused"
    assert "Memory couldn't be searched" in result["content"]
    assert "What you remember" not in stub.prompts[0][0].text
    assert turns(client, started)[-1]["status"] == "done"
    assert "couldn't search memory" in caplog.text


def test_an_agentcore_error_on_the_save_is_a_warning_and_the_turn_is_done(
    client, model, memory, monkeypatch, caplog
):
    def denied(op):
        raise DENIED

    monkeypatch.setattr(memory, "put_event", denied)
    model(ANSWER)
    started = take(client, "What's on my plate?")
    assert turns(client, started)[-1]["status"] == "done"
    assert "wasn't saved to memory" in caplog.text


def test_without_memory_a_turn_has_no_memory_card(client, model, monkeypatch):
    monkeypatch.delenv("UNDERCOVER_COPILOT_MEMORY_ID", raising=False)
    model(ANSWER)
    started = take(client, "What's on my plate?")
    assert steps(client, started) == []
    assert turns(client, started)[-1]["status"] == "done"
