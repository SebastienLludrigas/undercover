import json
import os
import time
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from openrouter import components

from backend import agent_service, auth, judge
from backend.claims import find_claim
from backend.db import engine
from backend.main import app
from backend.payout_rules import Payout
from backend.payouts import keep_calculation
from backend.seed import seed

KEY = ec.generate_private_key(ec.SECP256R1())
"""The key the tests sign handlers' tokens with, in place of Supabase Auth's."""

DANA = "dana.whitfield@undercover.example"
MARCUS = "marcus.oyelaran@undercover.example"
PRIYA = "priya.raman@undercover.example"

API_KEY = "the-tests-agent-key-of-at-least-32-characters"
"""The agent's API key in the tests, in place of the one in .env."""

AGENT = {"X-API-Key": API_KEY}
"""The headers of a request from the agent's side."""

MAKER = "UnderCover Agent, version 1"
"""Who made the decisions the tests record."""


def file_calculation(claim_id, payout):
    """Keep a calculation of the payout for the claim's current attempt, as
    calculate_payout keeps it."""
    worked_out: Payout = {
        "calculation": [{"step": "The covered amount", "amount": payout}],
        "payout": payout,
        "needs_sign_off": False,
    }
    with engine().begin() as db:
        keep_calculation(db, find_claim(db, claim_id), worked_out)


def decide(client, claim_id, decision="approve", payout=420.0, **record):
    """Record a decision on a claim in progress, as the agent does: an approval
    with its calculation on file first, and every decision with its maker. The
    record may name its own section and reason. The suite's one way to record a
    decision."""
    if decision == "approve":
        file_calculation(claim_id, payout)
    body = {
        "decision": decision,
        "payout": payout,
        "section": "3. Trip Delay",
        "reason": "The delay was covered.",
        "decided_by": MAKER,
        **record,
    }
    return client.post(f"/api/claims/{claim_id}/decision", json=body)


def token(email, key=KEY, expires_in=3600):
    """A Supabase-style access token for a handler's email."""
    claims = {
        "email": email,
        "aud": "authenticated",
        "exp": int(time.time()) + expires_in,
    }
    return jwt.encode(claims, key, algorithm="ES256")


def signed_in_as(email, **kwargs):
    """The headers of a request from a signed-in handler."""
    return {"Authorization": f"Bearer {token(email, **kwargs)}"}


@pytest.fixture(autouse=True)
def test_keys(monkeypatch):
    """Check tokens against the tests' key, in place of Supabase's public keys."""
    found = SimpleNamespace(key=KEY.public_key())
    keys = SimpleNamespace(get_signing_key_from_jwt=lambda _: found)
    monkeypatch.setattr(auth, "keys", lambda: keys)


def jev(score, probabilities, same_grounds, same_section, cost):
    """Jev's answer to the judge's three questions, as the SDK gives it back."""
    return components.DecisionsResponse.model_validate(
        {
            "answers": {
                "grade": {
                    "type": "score",
                    "score": score,
                    "probabilities": probabilities,
                },
                "same_grounds": {"type": "noul", "noul": same_grounds},
                "same_section": {"type": "noul", "noul": same_section},
            },
            "model": judge.JEV,
            "usage": {"input_tokens": 400, "output_tokens": 3, "cost": cost},
        }
    )


B = jev(2.0, {"0": 0.05, "1": 0.15, "2": 0.6, "3": 0.2}, 0.9, 0.8, 0.0001)
"""A B, with the same grounds and section, for $0.0001."""


@pytest.fixture(autouse=True)
def judge_calls(monkeypatch):
    """Stub Jev's one call so no test reaches it: it keeps each state it is asked
    about and grades it B. MODEL_NAME is unset, so the judge is called."""
    calls = []

    def ask(state):
        calls.append(state)
        return B

    monkeypatch.setattr(judge, "ask", ask)
    monkeypatch.delenv("MODEL_NAME", raising=False)
    return calls


@pytest.fixture(autouse=True)
def agent_api_key(monkeypatch):
    """Give the backend and the agent the tests' API key."""
    monkeypatch.setenv("UNDERCOVER_API_KEY", API_KEY)


@pytest.fixture(autouse=True)
def no_aws_settings(monkeypatch):
    """Keep the tests off AgentCore Runtime and Identity, whatever the shell has."""
    monkeypatch.delenv("UNDERCOVER_AGENT_RUNTIME", raising=False)
    for name in list(os.environ):
        if name.startswith("AGENTCORE_CREDENTIAL_"):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def no_database_url(monkeypatch):
    """Keep the tests on SQLite, whatever DATABASE_URL the shell has."""
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A client for the backend on a freshly seeded temporary database, signed in
    as Dana Whitfield and sending the agent's key, so it can call any route."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "undercover.db"))
    seed(engine())
    return TestClient(app, headers=signed_in_as(DANA) | AGENT)


def agent_client(handle):
    """Make the agent service's client answer with `handle`, in place of the
    network."""
    return lambda: httpx.Client(
        base_url="http://agent", transport=httpx.MockTransport(handle)
    )


@pytest.fixture(autouse=True)
def agent_calls(monkeypatch):
    """Record the payloads the backend sends the agent, which accepts each."""
    calls = []

    def record(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"accepted": True})

    monkeypatch.setattr(agent_service, "client", agent_client(record))
    return calls
