"""A senior handler's answer to an approval held for a sign-off, read from the
app's record of the claim, never from a request."""

from typing import Any

Answer = dict[str, Any]
"""Who answered, and how: `{"answer": "signed_off", "by": ...}`, or
`{"answer": "sent_back", "by": ..., "note": ...}`."""


def answer_of(claim: dict[str, Any]) -> Answer | None:
    """The handler's answer to a held claim as the app records it: signed off by
    whom once the sign-off has paid it; sent back by whom with which note, the
    latest, while the claim has no decision of its own again; or None while it
    waits."""
    decision = claim["decision"]
    if claim["status"] == "decided" and decision and decision["signed_off_by"]:
        return {"answer": "signed_off", "by": decision["signed_off_by"]}
    if decision is None and claim["sent_back_decisions"]:
        latest = claim["sent_back_decisions"][-1]
        return {
            "answer": "sent_back",
            "by": latest["sent_back_by"],
            "note": latest["note"],
        }
    return None


def sent_back_message(answer: Answer) -> str:
    """The message that gives the model a handler's note on a decision sent back,
    and how to treat it."""
    return (
        f"{answer['by']}, a senior claims handler, sent your decision back with "
        f'this note: "{answer["note"]}". Your earlier decision no longer stands, '
        "and nothing has been paid on it. Treat the note as a senior handler's "
        "review of your decision: check what it asks against the policy wording "
        "and the claims manual, as you check everything else, and record a new "
        "decision. When the wording doesn't support what the note asks, refer the "
        "claim to a handler and say why."
    )
