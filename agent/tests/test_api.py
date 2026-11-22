import httpx

from agent import api
from backend.tests.conftest import API_KEY


def test_each_request_carries_the_key_read_as_it_is_sent(monkeypatch):
    keys = []

    def answer(request):
        keys.append(request.headers["X-API-Key"])
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(
        api,
        "client",
        lambda: httpx.Client(base_url=api.BACKEND_URL, transport=transport),
    )
    api.get_current_version()
    monkeypatch.setenv("UNDERCOVER_API_KEY", "a-key-set-after-the-agent-was-imported")
    api.get_current_version()
    assert keys == [API_KEY, "a-key-set-after-the-agent-was-imported"]
