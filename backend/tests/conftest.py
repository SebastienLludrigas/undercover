import httpx
import pytest
from fastapi.testclient import TestClient

from backend import agent_service
from backend.db import engine
from backend.main import app
from backend.seed import seed


@pytest.fixture(autouse=True)
def no_database_url(monkeypatch):
    """Keep the tests on SQLite, whatever DATABASE_URL the shell has."""
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A client for the backend on a freshly seeded temporary database."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "undercover.db"))
    seed(engine())
    return TestClient(app)


def agent_client(handle):
    """Make the agent service's client answer with `handle`, in place of the
    network."""
    return lambda: httpx.Client(
        base_url="http://agent", transport=httpx.MockTransport(handle)
    )


@pytest.fixture(autouse=True)
def agent_calls(monkeypatch):
    """Record the backend's calls to the agent's service, which answers 202."""
    calls = []

    def record(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(202)

    monkeypatch.setattr(agent_service, "client", agent_client(record))
    return calls
