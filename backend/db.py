"""The UnderCover database: where it lives and its connections."""

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends
from sqlalchemy import Connection, Engine, Executable, create_engine, select
from sqlalchemy.pool import NullPool

from backend.tables import settings

ROOT = Path(__file__).resolve().parent.parent

SCHEMA = "undercover"


def db_path() -> Path:
    """Return the SQLite file named in UNDERCOVER_DB, or undercover.db at the root."""
    return Path(os.getenv("UNDERCOVER_DB") or ROOT / "undercover.db")


@cache
def engine_for(url: str) -> Engine:
    """Create the one engine for a database URL. SQLite opens a connection per
    use; Postgres keeps a pool of 4, in the undercover schema, and a request waits
    up to 120 seconds for a connection, since 25 claim agents send requests at
    once."""
    if url.startswith("sqlite"):
        return create_engine(url, poolclass=NullPool)
    return create_engine(
        url,
        connect_args={"options": f"-c search_path={SCHEMA}"},
        pool_size=4,
        max_overflow=0,
        pool_timeout=120,
    )


def engine() -> Engine:
    """Return the engine for Postgres at DATABASE_URL, or for SQLite at db_path()."""
    return engine_for(os.getenv("DATABASE_URL") or f"sqlite:///{db_path()}")


def is_postgres(on: Engine) -> bool:
    """Say whether the engine is on Postgres rather than SQLite."""
    return on.dialect.name == "postgresql"


def get_db() -> Iterator[Connection]:
    """Open a connection for one request and close it afterwards."""
    with engine().connect() as conn:
        yield conn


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
