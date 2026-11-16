"""Who is signed in: a handler's Supabase access token, checked against the
project's public keys, and the handler it belongs to."""

import os
from functools import cache
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from backend.db import DB, first_row
from backend.tables import handlers

bearer = HTTPBearer(auto_error=False)

Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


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


def signed_in(db: DB, credentials: Bearer) -> dict[str, Any]:
    """Return the signed-in handler, or raise a 401. It reads in a transaction of
    its own, so the action's transaction can begin after it."""
    if credentials is None:
        raise HTTPException(401, "Please sign in")
    email = email_in(credentials.credentials)
    with db.begin():
        handler = first_row(db, select(handlers).where(handlers.c.email == email))
    if handler is None:
        raise HTTPException(401, f"{email} isn't one of our handlers")
    return handler


SignedIn = Annotated[dict[str, Any], Depends(signed_in)]


def approver(handler: SignedIn) -> dict[str, Any]:
    """Return the signed-in handler if they can sign off payouts over the limit,
    or raise a 403."""
    if not handler["can_approve_over_limit"]:
        raise HTTPException(
            403, f"{handler['name']} can't sign off payouts over the limit"
        )
    return handler


Approver = Annotated[dict[str, Any], Depends(approver)]
