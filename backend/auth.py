"""Who is calling: the agent with its API key, or a signed-in handler, whose
Supabase access token is checked against the project's public keys."""

import os
import secrets
from functools import cache
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from backend.db import DB, first_row
from backend.tables import handlers

bearer = HTTPBearer(auto_error=False)

Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]

KEY_HEADER = "X-API-Key"

api_key = APIKeyHeader(name=KEY_HEADER, auto_error=False)

ApiKey = Annotated[str | None, Depends(api_key)]


def has_agent_key(key: str | None) -> bool:
    """Whether a request's key is the agent's, UNDERCOVER_API_KEY, read on each
    request and compared in constant time. Without the setting, no key is."""
    expected = os.getenv("UNDERCOVER_API_KEY") or ""
    if not expected or key is None:
        return False
    return secrets.compare_digest(key.encode(), expected.encode())


def agent_key(key: ApiKey) -> None:
    """Raise a 401 unless the request carries the agent's API key."""
    if not has_agent_key(key):
        raise HTTPException(401, "This needs the agent's API key")


@cache
def keys() -> jwt.PyJWKClient:
    """The Supabase project's public keys, under VITE_SUPABASE_URL, read once."""
    url = os.environ["VITE_SUPABASE_URL"]
    return jwt.PyJWKClient(f"{url}/auth/v1/.well-known/jwks.json")


def email_in(token: str) -> str:
    """Return the email in a valid access token, or raise a 401."""
    try:
        key = keys().get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token, key, algorithms=["ES256", "RS256"], audience="authenticated"
        )
    except jwt.PyJWTError as error:
        raise HTTPException(401, "Please sign in again") from error
    return claims["email"]


def signed_in(db: DB, credentials: Bearer, request: Request) -> dict[str, Any]:
    """Return the signed-in handler, or raise a 401, or a 403 for a request that
    carries the agent's key, which is the agent's whatever else it carries. It
    reads in a transaction of its own, so the action's transaction can begin after
    it. The key is read from the request itself, so a handler's route doesn't
    offer it in the API's description."""
    if has_agent_key(request.headers.get(KEY_HEADER)):
        raise HTTPException(403, "The agent's key can't stand in for a handler")
    if credentials is None:
        raise HTTPException(401, "Please sign in")
    email = email_in(credentials.credentials)
    with db.begin():
        handler = first_row(db, select(handlers).where(handlers.c.email == email))
    if handler is None:
        raise HTTPException(401, f"{email} isn't one of our handlers")
    return handler


SignedIn = Annotated[dict[str, Any], Depends(signed_in)]


def sign_in(_: SignedIn, credentials: Bearer) -> str:
    """The signed-in handler's own access token, once `signed_in` has checked it,
    for the app to pass on to the Copilot as theirs."""
    return credentials.credentials if credentials else ""


SignIn = Annotated[str, Depends(sign_in)]


def agent_or_handler(
    db: DB, key: ApiKey, credentials: Bearer, request: Request
) -> None:
    """Let the agent in with its key, and otherwise a signed-in handler, or raise
    a 401 with neither."""
    if has_agent_key(key):
        return
    if credentials is None:
        raise HTTPException(401, "Sign in, or send the agent's API key")
    signed_in(db, credentials, request)


def approver(handler: SignedIn) -> dict[str, Any]:
    """Return the signed-in handler if they can sign off payouts over the limit,
    or raise a 403."""
    if not handler["can_approve_over_limit"]:
        raise HTTPException(
            403, f"{handler['name']} can't sign off payouts over the limit"
        )
    return handler


Approver = Annotated[dict[str, Any], Depends(approver)]
