"""A senior handler's answer to an approval held for a sign-off, read from the
app's record of the claim, never from a request."""

from typing import Any

Answer = dict[str, Any]
"""Who answered, and how: `{"answer": "signed_off", "by": ...}`."""


def answer_of(claim: dict[str, Any]) -> Answer | None:
    """The handler's answer to a held claim as the app records it: signed off by
    whom once the sign-off has paid it, or None while it waits."""
    decision = claim["decision"]
    if claim["status"] == "decided" and decision and decision["signed_off_by"]:
        return {"answer": "signed_off", "by": decision["signed_off_by"]}
    return None
