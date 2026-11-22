import asyncio

import anyio
import httpx
from sqlalchemy import create_engine
from sqlalchemy.pool import QueuePool

from backend import db
from backend.db import engine_for
from backend.main import app
from backend.tests.conftest import DANA, signed_in_as


def test_on_postgres_the_engine_has_four_connections_and_waits_for_one():
    pool = engine_for("postgresql+psycopg://user:secret@localhost/db").pool
    assert isinstance(pool, QueuePool)
    assert pool.size() == 4
    assert pool.timeout() == 120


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
