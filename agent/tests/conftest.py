import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import BaseCallbackHandler

from agent import api, dispatcher, harness, service
from agent.tests.test_claim import check_stub
from backend import agent_service
from backend.db import engine
from backend.main import app
from backend.seed import seed
from backend.tests.conftest import (  # noqa: F401
    AGENT,
    DANA,
    agent_api_key,
    judge_calls,
    signed_in_as,
    test_keys,
)


class Recorder(BaseCallbackHandler):
    """Records the Langfuse session and tags of each root run, in place of
    Langfuse's handler."""

    def __init__(self):
        self.roots = []
        self.tags = []

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, **kw):
        if parent_run_id is None:
            self.roots.append(kw["metadata"]["langfuse_session_id"])
            self.tags.append(kw["metadata"].get("langfuse_tags"))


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


@pytest.fixture(autouse=True)
def real_dispatch_retry(monkeypatch):
    """Retry the dispatcher's worker at once, with its three attempts, and build the
    dispatcher with that policy. Returns the real policy."""
    real = dispatcher.RETRY
    monkeypatch.setattr(
        dispatcher, "RETRY", real._replace(initial_interval=0, jitter=False)
    )
    dispatcher.dispatcher.cache_clear()
    return real


@pytest.fixture(autouse=True)
def security_check(monkeypatch):
    """Give the security check a stub that passes every claim, so the claim agent's
    scripts don't change. Returns the stub."""
    passing = check_stub()
    monkeypatch.setattr(harness, "check_model", lambda: passing)
    return passing


@pytest.fixture
def recorder(monkeypatch):
    """Trace the claim agents' runs with a Recorder."""
    found = Recorder()
    monkeypatch.setattr(harness, "tracing", lambda: [found])
    return found


class AppTransport(httpx.BaseTransport):
    """Send httpx requests to an app in the test process: the agent's to the
    backend, and the backend's to the agent's service.

    Starlette's TestClient is built on httpx2, so the clients stay real httpx
    clients, as in production, and only the transport goes through TestClient.
    """

    def __init__(self, target):
        self.target = target

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = TestClient(self.target).request(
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
    """Point the agent at the backend on a freshly seeded temporary database, and
    the backend at the agent's service, both in process. The agent's requests carry
    its key alone; the test's own client is signed in as Dana Whitfield and sends
    the key too."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "undercover.db"))
    seed(engine())
    monkeypatch.setattr(
        api,
        "client",
        lambda: httpx.Client(base_url=api.BACKEND_URL, transport=AppTransport(app)),
    )
    monkeypatch.setattr(
        agent_service,
        "client",
        lambda: httpx.Client(
            base_url="http://agent", transport=AppTransport(service.app)
        ),
    )
    return TestClient(app, headers=signed_in_as(DANA) | AGENT)
