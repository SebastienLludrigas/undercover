import asyncio

import anyio
import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool, QueuePool

from backend import db
from backend.db import engine_for
from backend.main import app
from backend.tests.conftest import DANA, signed_in_as

POOLER = "postgresql+psycopg://user:secret@127.0.0.1:6543/postgres"
"""Supabase's transaction pooler, as Lambda reaches it; never reached by the tests."""


class Connecting(Exception):
    """Stops a connection before it reaches a database."""


@pytest.fixture
def fresh_engines():
    """Build each engine anew for the test, and forget it afterwards."""
    engine_for.cache_clear()
    yield
    engine_for.cache_clear()


def connections(engine):
    """Use the engine twice, stopping each connection before it reaches a database,
    and return the arguments each one was opened with."""
    opened = []

    @event.listens_for(engine, "do_connect")
    def stop(dialect, record, cargs, cparams):
        opened.append(cparams)
        raise Connecting

    for _ in range(2):
        with pytest.raises(Connecting):
            engine.connect()
    return opened


def test_on_postgres_the_engine_has_four_connections_and_waits_for_one(
    fresh_engines, monkeypatch
):
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    pool = engine_for("postgresql+psycopg://user:secret@localhost/db").pool
    assert isinstance(pool, QueuePool)
    assert pool.size() == 4
    assert pool.timeout() == 120


def test_on_lambda_each_use_opens_a_connection_for_the_pooler(
    fresh_engines, monkeypatch
):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "undercover")
    engine = engine_for(POOLER)
    assert isinstance(engine.pool, NullPool)
    opened = connections(engine)
    assert len(opened) == 2
    for cparams in opened:
        assert cparams["prepare_threshold"] is None
        assert cparams["options"] == "-c search_path=undercover"


def test_more_requests_than_threads_all_get_a_connection(client, monkeypatch):
    """Requests beyond the threads, each needing one of the pool's connections, are
    all answered: none holds a thread while it waits, so no deadlock."""
    pooled = create_engine(
        f"sqlite:///{db.db_path()}",
        pool_size=db.CONNECTIONS,
        max_overflow=0,
        pool_timeout=1,
    )
    monkeypatch.setattr(db, "engine", lambda: pooled)
    requests = db.CONNECTIONS + 2

    async def at_once() -> list[int]:
        anyio.to_thread.current_default_thread_limiter().total_tokens = 2
        transport = httpx.ASGITransport(app=app)
        headers = signed_in_as(DANA)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://t", headers=headers
        ) as http:
            answers = await asyncio.gather(
                *(http.get("/api/claims") for _ in range(requests))
            )
        return [answer.status_code for answer in answers]

    assert anyio.run(at_once) == [200] * requests
