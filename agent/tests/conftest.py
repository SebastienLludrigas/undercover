import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import BaseCallbackHandler

from agent import api, dispatcher, entrypoint, gateway, harness, mcp_client
from agent.tests.stand_in_gateway import StandInGateway
from agent.tests.stand_in_memory import StandInMemory
from agent.tests.test_claim import check_stub
from backend import agent_service
from backend.db import engine
from backend.main import app
from backend.seed import seed
from backend.tests.conftest import (  # noqa: F401
    AGENT,
    API_KEY,
    DANA,
    EitherSide,
    agent_api_key,
    agent_client,
    judge_calls,
    no_aws_settings,
    signed_in_as,
    test_keys,
)
from backend.tests.test_runs import running_dispatch
from context.server import build_server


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


GATEWAY_URL = "http://gateway/mcp"

STAND_IN_KEY = "AKIASTANDIN"
"""The access key of the stand-in AWS credentials."""


@pytest.fixture(autouse=True)
def no_database_url(monkeypatch):
    """Keep the tests on SQLite, whatever DATABASE_URL the shell has."""
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture(autouse=True)
def no_agent_settings(monkeypatch):
    """Put the agent on the direct route with no memory, whatever the shell has,
    and forget the tools and the credentials an earlier test listed or read."""
    for name in [
        "UNDERCOVER_GATEWAY_URL",
        "UNDERCOVER_CONTEXT",
        "UNDERCOVER_MEMORY_ID",
        "UNDERCOVER_API",
    ]:
        monkeypatch.delenv(name, raising=False)
    mcp_client.tools.cache_clear()
    gateway.signing.cache_clear()


@pytest.fixture(autouse=True)
def stand_in_aws(monkeypatch, tmp_path):
    """Give boto3 stand-in credentials and a region, and none of the AWS CLI's."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", STAND_IN_KEY)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "stand-in-secret")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "no-aws-config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "no-aws-keys"))
    for name in ["AWS_PROFILE", "AWS_SESSION_TOKEN", "AWS_REGION"]:
        monkeypatch.delenv(name, raising=False)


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
    """Send httpx requests, with their path and query, to an app in the test
    process: the agent's and the Copilot's to the backend, and the backend's to
    the agent's AgentCore app.

    Starlette's TestClient is built on httpx2, so the clients stay real httpx
    clients, as in production, and only the transport goes through TestClient.
    """

    def __init__(self, target):
        self.target = target

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = TestClient(self.target).request(
            request.method,
            request.url.raw_path.decode(),
            content=request.content,
            headers=dict(request.headers),
        )
        return httpx.Response(
            response.status_code,
            headers=dict(response.headers),
            content=response.content,
        )


BEARER = {"Authorization": f"Bearer {API_KEY}"}
"""The agent's key, as the app sends it to the AgentCore app off Runtime."""

ACCEPTED = {"accepted": True}


def invoke(payload, headers=BEARER, target=entrypoint.app):
    """Post one payload to an AgentCore app, the agent's unless another is given,
    and return its answer at once."""
    return TestClient(target).post("/invocations", json=payload, headers=headers)


def ping(target=entrypoint.app) -> str:
    """An AgentCore app's status, the agent's unless another is given: Healthy,
    or HealthyBusy while work goes on."""
    return TestClient(target).get("/ping").json()["status"]


def settle(target=entrypoint.app):
    """Wait on an AgentCore app's /ping, the agent's unless another is given, for
    the work its requests started to end."""
    deadline = time.monotonic() + 30
    while ping(target) != "Healthy":
        assert time.monotonic() < deadline, "The agent's work never ended"
        time.sleep(0.01)


def ask(payload):
    """Post one payload to the AgentCore app, wait for the work it started to end,
    and return the answer."""
    answer = invoke(payload)
    settle()
    return answer


class SettlingTransport(AppTransport):
    """An AgentCore app in the test process, the agent's or the Copilot's, which
    answers the backend once the work it accepted has ended, as its /ping tells.
    A stop starts no work, so its answer comes at once, while the work it stops
    goes on."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)
        stop = json.loads(request.content)["operation"] == "stop_round"
        if response.json() == ACCEPTED and not stop:
            settle(self.target)
        return response


class Servers(httpx.AsyncBaseTransport):
    """Send the MCP client's requests to servers in the test process, by host."""

    def __init__(self):
        self.transports = {}

    def serve(self, host, server):
        self.transports[host] = httpx.ASGITransport(app=server)

    async def handle_async_request(self, request):
        return await self.transports[request.url.host].handle_async_request(request)


async def context_layer(scope, receive, send):
    """The context layer's server, built for each request as on Lambda."""
    server = build_server()
    app = server.streamable_http_app()
    async with server.session_manager.run():
        await app(scope, receive, send)


@pytest.fixture(autouse=True)
def servers(monkeypatch):
    """Serve the context layer at the laptop's address in the test process, for
    the MCP client, which reaches no other server unless a test adds it."""
    found = Servers()
    found.serve("127.0.0.1", context_layer)

    def http_client(headers=None, timeout=None, auth=None):
        return httpx.AsyncClient(
            headers=headers, timeout=timeout, auth=auth, transport=found
        )

    monkeypatch.setattr(mcp_client, "http_client", http_client)
    return found


@pytest.fixture
def stand_in_gateway(servers):
    """Serve the stand-in Gateway at GATEWAY_URL in the test process."""
    found = StandInGateway()
    servers.serve("gateway", found)
    return found


@pytest.fixture
def on_gateway(client, stand_in_gateway, monkeypatch):
    """Put the claim agent on the stand-in Gateway's route."""
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", GATEWAY_URL)
    return stand_in_gateway


MEMORY_ID = "memory-stand-in"
"""The UNDERCOVER_MEMORY_ID the tests turn memory on with."""


@pytest.fixture
def memory(monkeypatch):
    """Turn memory on, with the stand-in in place of the AgentCore Memory each claim
    run would build, which keeps the settings it is built with."""
    found = StandInMemory()

    def agentcore(**settings):
        found.built.append(settings)
        return found

    monkeypatch.setenv("UNDERCOVER_MEMORY_ID", MEMORY_ID)
    monkeypatch.setattr(harness, "AgentCoreMemoryStore", agentcore)
    return found


@pytest.fixture(params=["direct", "gateway"])
def route(request, client, stand_in_gateway, monkeypatch):
    """Run the test on each route: direct, and the stand-in Gateway's."""
    if request.param == "gateway":
        monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", GATEWAY_URL)
    return request.param


@pytest.fixture(autouse=True)
def not_ready():
    """Give each test an agent that gets ready on its first request."""
    entrypoint.ready.cache_clear()
    yield
    entrypoint.ready.cache_clear()


@pytest.fixture
def run_id(client):
    running_dispatch(client)
    return "run-1"


@pytest.fixture
def unheard(monkeypatch):
    """Keep the backend's calls to the agent from reaching it, so a
    sign-off leaves the claim paused. Returns the calls."""
    calls = []

    def record(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=ACCEPTED)

    monkeypatch.setattr(agent_service, "client", agent_client(record))
    return calls


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Point the agent at the backend on a freshly seeded temporary database, and
    the backend at the agent's AgentCore app, both in process, each call to the
    app answered once the work it started has ended. The agent's requests carry
    its key alone, and the test's own client calls each route from its own side."""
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
            base_url="http://agent", transport=SettlingTransport(entrypoint.app)
        ),
    )
    return EitherSide(app)
