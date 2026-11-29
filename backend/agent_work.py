"""One piece of the agent's work at a time. Each start takes the agent's turn in
its transaction, stops work the app hasn't heard about for five minutes, and is
refused while other work is going; then it commits its work and hands it over to
the agent, undoing it when the agent doesn't take it."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import Connection, select, update

from backend import agent_service
from backend.db import all_rows, first_row, now
from backend.round_state import WORKING, stop
from backend.tables import agent_work, rounds, runs

QUIET = timedelta(minutes=5)
"""How long the app waits to hear from the agent's work before it counts as
stopped."""

STOPPED_ANSWERING = "The agent stopped answering"


def quiet_since() -> str:
    """The time before which work the app last heard about counts as stopped."""
    return (datetime.now(UTC) - QUIET).isoformat(timespec="seconds")


OUTSIDE_A_ROUND = (runs.c.status == "running", runs.c.round_id.is_(None))
"""A running run of its own: a round's evaluation counts as its round."""


def take_turn(db: Connection) -> None:
    """Take the agent's turn, held until the transaction commits, stop the work
    gone quiet, and raise a 409 naming the work still going."""
    db.execute(update(agent_work).values(taken_at=now()))
    stop_quiet_work(db, quiet_since())
    refuse_while_going(db)


def stop_quiet_work(db: Connection, since: str) -> None:
    """Stop the runs of their own and the working rounds the app last heard about
    before `since`, each only while it's still going and still quiet."""
    db.execute(
        update(runs)
        .where(*OUTSIDE_A_ROUND, runs.c.heard_at < since)
        .values(status="stopped", stop_reason=STOPPED_ANSWERING)
    )
    quiet = (WORKING, rounds.c.heard_at < since)
    for found in all_rows(db, select(rounds).where(*quiet)):
        stop(db, found, STOPPED_ANSWERING, *quiet)


def refuse_while_going(db: Connection) -> None:
    """Raise a 409 naming the run of its own or the working round that's going."""
    run = first_row(db, select(runs.c.kind).where(*OUTSIDE_A_ROUND))
    if run is not None:
        what = "A dispatch" if run["kind"] == "dispatch" else "An evaluation"
        raise HTTPException(409, f"{what} is running")
    found = first_row(db, select(rounds.c.round_no).where(WORKING))
    if found is not None:
        raise HTTPException(409, f"Round {found['round_no']} is running")


def hand_over(
    db: Connection, ask: Callable[[], object], undo: Callable[[str], object]
) -> None:
    """Ask the agent to do the work just committed. When it doesn't take it, undo
    the work with the handler's answer as the reason, commit, and pass the answer
    on. An answer that may have come too late leaves the work as it is."""
    try:
        ask()
    except agent_service.NotTaken as error:
        with db.begin():
            undo(error.detail)
        raise
