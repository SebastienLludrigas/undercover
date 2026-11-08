import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import BaseCallbackHandler

from agent import api, harness
from backend.db import engine
from backend.main import app
from backend.seed import seed


class Recorder(BaseCallbackHandler):
    """Records the Langfuse session of each root run, in place of Langfuse's
    handler."""

    def __init__(self):
        self.roots = []

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, **kw):
        if parent_run_id is None:
            self.roots.append(kw["metadata"]["langfuse_session_id"])


@pytest.fixture(autouse=True)
def no_database_url(monkeypatch):
    """Keep the tests on SQLite, whatever DATABASE_URL the shell has."""
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    """Retry the model at once, and build the claim graph with that policy."""
    monkeypatch.setattr(harness, "RETRY_DELAY", 0)
    instant = harness.MODEL_RETRY._replace(initial_interval=0, jitter=False)
    monkeypatch.setattr(harness, "MODEL_RETRY", instant)
    harness.claim_graph.cache_clear()


@pytest.fixture
def recorder(monkeypatch):
    """Trace the claim agents' runs with a Recorder."""
    found = Recorder()
    monkeypatch.setattr(harness, "tracing", lambda: [found])
    return found


class BackendTransport(httpx.BaseTransport):
    """Send the agent's httpx requests to the backend app in the test process.

    Starlette's TestClient is built on httpx2, so the agent keeps a real httpx
    client, as in production, and only the transport goes through TestClient.
    """

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = TestClient(app).request(
            request.method,
            request.url.path,
            content=request.content,
            headers=dict(request.headers),
        )
        return httpx.Response(
            response.status_code,
            headers=dict(response.headers),
            content=response.content,
        )


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Point the agent at the backend on a freshly seeded temporary database."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "undercover.db"))
    seed(engine())
    monkeypatch.setattr(
        api,
        "client",
        lambda: httpx.Client(base_url=api.BACKEND_URL, transport=BackendTransport()),
    )
    return TestClient(app)
