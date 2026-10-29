"""Read operations on what the agent reads: the policy wording and the claims
manual, section by section, and its own instructions."""

import re
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException

from backend.db import DB, setting

router = APIRouter(prefix="/api")

Document = Literal["policy_wording", "claims_manual"]

HEADING = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)

INSTRUCTIONS = Path(__file__).parent / "instructions"


def sections(text: str) -> list[dict[str, Any]]:
    """Split a document into its numbered `## ` sections, each with its text."""
    headings = list(HEADING.finditer(text))
    ends = [heading.start() for heading in headings[1:]] + [len(text)]
    return [
        {
            "number": int(heading[1]),
            "title": heading[2],
            "text": text[heading.end() : end].strip(),
        }
        for heading, end in zip(headings, ends, strict=True)
    ]


@router.get("/documents/{document}/sections", operation_id="list_sections")
def list_sections(document: Document, db: DB) -> list[dict[str, Any]]:
    """List a document's sections, each with its number and title."""
    return [
        {"number": section["number"], "title": section["title"]}
        for section in sections(setting(db, document))
    ]


@router.get("/documents/{document}/sections/{number}", operation_id="read_section")
def read_section(document: Document, number: int, db: DB) -> dict[str, Any]:
    """Read one section of a document: its number, title and text."""
    for section in sections(setting(db, document)):
        if section["number"] == number:
            return {"document": document, **section}
    raise HTTPException(404, f"Section {number} of {document} not found")


@router.get("/instructions", operation_id="get_instructions")
def get_instructions() -> dict[str, str]:
    """Get the agent's instructions for running the queue and for working a claim."""
    return {
        kind: (INSTRUCTIONS / f"{kind}.md").read_text(encoding="utf-8")
        for kind in ["queue", "claim"]
    }
