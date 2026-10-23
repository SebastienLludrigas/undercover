import httpx
import pytest
from fastapi.testclient import TestClient

from agent import api
from backend.main import app
from backend.seed import seed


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
    path = tmp_path / "undercover.db"
    monkeypatch.setenv("UNDERCOVER_DB", str(path))
    seed(path)
    monkeypatch.setattr(
        api,
        "client",
        lambda: httpx.Client(base_url=api.BACKEND_URL, transport=BackendTransport()),
    )
    return TestClient(app)
