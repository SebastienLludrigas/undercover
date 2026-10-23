import json

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

import agent.__main__ as cli
from agent import main
from backend.db import connect, db_path

DECISIONS = {"CLM-1001": ("approve", 420.0), "CLM-1010": ("approve", 1350.0)}


class DecidingModel(GenericFakeChatModel):
    """A stub model that records a decision on the claim it is asked about."""

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if isinstance(messages[-1], ToolMessage):
            reply = AIMessage(content="Done.")
        else:
            claim_id = messages[-1].text.split()[-1].rstrip(".")
            decision, payout = DECISIONS.get(claim_id, ("refer", 0.0))
            args = {
                "claim_id": claim_id,
                "decision": decision,
                "payout": payout,
                "section": "10. How we work out your payment",
                "reason": "The reason.",
            }
            call = {"name": "record_decision", "args": args, "id": claim_id}
            reply = AIMessage(content="", tool_calls=[call])
        return ChatResult(generations=[ChatGeneration(message=reply)])


def only_waiting(*claim_ids):
    """Leave only the given claims waiting; CLM-1004 is in progress."""
    db = connect(db_path())
    with db:
        db.execute("UPDATE claims SET status = 'decided'")
        db.execute(
            "UPDATE claims SET status = 'in_progress' WHERE claim_id = 'CLM-1004'"
        )
        for claim_id in claim_ids:
            db.execute(
                "UPDATE claims SET status = 'waiting' WHERE claim_id = ?", (claim_id,)
            )
    db.close()


def test_work_queue(client, monkeypatch, capsys):
    monkeypatch.setattr(main, "model", lambda: DecidingModel(messages=iter([])))
    only_waiting("CLM-1001", "CLM-1002", "CLM-1010")
    cli.main([])
    assert capsys.readouterr().out.splitlines() == [
        "CLM-1001  approve  $420.00",
        "CLM-1002  refer  $0.00",
        "CLM-1010  approve  $1,350.00  waiting for sign-off",
        "2 approve, 1 refer",
    ]
    for claim_id in ["CLM-1001", "CLM-1002", "CLM-1010"]:
        steps = client.get(f"/api/claims/{claim_id}/steps").json()
        calls = [json.loads(s["content"]) for s in steps if s["kind"] == "tool_call"]
        assert [c["name"] for c in calls] == ["record_decision"]
    assert client.get("/api/claims/CLM-1004/steps").json() == []


def test_a_failing_claim_does_not_stop_the_queue(client, monkeypatch, capsys):
    monkeypatch.setattr(main, "model", lambda: DecidingModel(messages=iter([])))
    only_waiting("CLM-1002")
    monkeypatch.setattr(cli, "waiting", lambda: ["CLM-1004", "CLM-1002"])
    cli.main([])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("CLM-1004  error  Client error '409 Conflict'")
    assert lines[1:] == ["CLM-1002  refer  $0.00", "1 error, 1 refer"]


def test_outcome_without_a_decision(client):
    assert cli.outcome("CLM-1003") == ("no decision", "no decision")
