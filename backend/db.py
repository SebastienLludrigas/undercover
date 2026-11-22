"""The UnderCover database: where it lives and its connections."""

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Annotated, Any

from anyio import Semaphore
from anyio.lowlevel import RunVar
from fastapi import Depends
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import Connection, Engine, Executable, create_engine, select
from sqlalchemy.pool import NullPool

from backend.tables import settings

ROOT = Path(__file__).resolve().parent.parent

SCHEMA = "undercover"

CONNECTIONS = 4
"""The most connections the backend opens to Postgres."""


def db_path() -> Path:
    """Return the SQLite file named in UNDERCOVER_DB, or undercover.db at the root."""
    return Path(os.getenv("UNDERCOVER_DB") or ROOT / "undercover.db")


@cache
def engine_for(url: str) -> Engine:
    """Create the one engine for a database URL. SQLite opens a connection per
    use. Postgres works in the undercover schema: on AWS Lambda, with a connection
    for each use and no prepared statements, for Supabase's transaction pooler;
    elsewhere, with a pool of CONNECTIONS, waiting up to 120 seconds for one."""
    if url.startswith("sqlite"):
        return create_engine(url, poolclass=NullPool)
    schema = {"options": f"-c search_path={SCHEMA}"}
    if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        pooler = schema | {"prepare_threshold": None}
        return create_engine(url, poolclass=NullPool, connect_args=pooler)
    return create_engine(
        url,
        connect_args=schema,
        pool_size=CONNECTIONS,
        max_overflow=0,
        pool_timeout=120,
    )


def engine() -> Engine:
    """Return the engine for Postgres at DATABASE_URL, or for SQLite at db_path()."""
    return engine_for(os.getenv("DATABASE_URL") or f"sqlite:///{db_path()}")


def is_postgres(on: Engine) -> bool:
    """Say whether the engine is on Postgres rather than SQLite."""
    return on.dialect.name == "postgresql"


_turns: RunVar[Semaphore] = RunVar("database_turns")


def turns() -> Semaphore:
    """Return the event loop's turns at the database, one per connection. A
    semaphore keeps to one event loop, so each loop has its own, as anyio does for
    its thread limiter."""
    try:
        return _turns.get()
    except LookupError:
        semaphore = Semaphore(CONNECTIONS)
        _turns.set(semaphore)
        return semaphore


async def get_db() -> AsyncIterator[Connection]:
    """Open a connection for one request once it has its turn, and close it
    afterwards. A request waits for its turn in the event loop, holding no thread,
    so no request can hold a connection while it waits for a thread that requests
    waiting for a connection hold: the deadlock a dispatch of 25 claim agents ran
    into."""
    async with turns():
        conn = await run_in_threadpool(engine().connect)
        try:
            yield conn
        finally:
            await run_in_threadpool(conn.close)


DB = Annotated[Connection, Depends(get_db)]


def first_row(db: Connection, query: Executable) -> dict[str, Any] | None:
    """Return the query's first row as a dict, or None."""
    row = db.execute(query).mappings().first()
    return dict(row) if row else None


def all_rows(db: Connection, query: Executable) -> list[dict[str, Any]]:
    """Return every row of the query as a dict."""
    return [dict(row) for row in db.execute(query).mappings()]


def now() -> str:
    """Return the current UTC time in ISO format."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def setting(db: Connection, key: str) -> Any:
    """Return one company setting."""
    return db.scalar(select(settings.c.value).where(settings.c.key == key))
