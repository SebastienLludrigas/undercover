from sqlalchemy.pool import QueuePool

from backend.db import engine_for


def test_on_postgres_the_engine_has_four_connections_and_waits_for_one():
    pool = engine_for("postgresql+psycopg://user:secret@localhost/db").pool
    assert isinstance(pool, QueuePool)
    assert pool.size() == 4
    assert pool.timeout() == 120
