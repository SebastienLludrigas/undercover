"""Data governance's seven files, read once when the process starts. Each YAML file
keeps its source. Each document is split at its numbered headings into sections
tagged with their document, number and title; its front matter gives its source and
version, and is part of no section."""

import re
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).parent

HEADING = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)

DOCUMENT_NAMES = ["policy_wording", "claims_manual"]


def load(name: str) -> dict[str, Any]:
    """Read one YAML file."""
    return yaml.safe_load((HERE / name).read_text(encoding="utf-8"))


def sections(document: str, body: str) -> list[dict[str, Any]]:
    """Split a document's body at its numbered headings into sections."""
    headings = list(HEADING.finditer(body))
    ends = [heading.start() for heading in headings[1:]] + [len(body)]
    return [
        {
            "document": document,
            "number": int(heading[1]),
            "title": heading[2],
            "text": body[heading.end() : end].strip(),
        }
        for heading, end in zip(headings, ends, strict=True)
    ]


def document(name: str) -> dict[str, Any]:
    """Read one document: its source and version from its front matter, and its
    sections."""
    _, front, body = (HERE / f"{name}.md").read_text(encoding="utf-8").split("---", 2)
    matter = yaml.safe_load(front)
    return {
        "source": matter["source"],
        "version": matter["version"],
        "sections": sections(name, body),
    }


DATA_DICTIONARY = load("data_dictionary.yaml")
GLOSSARY = load("glossary.yaml")
PLANS = load("plans.yaml")
CLAIM_RULES = load("claim_rules.yaml")
REFERENCE_DATA = load("reference_data.yaml")
DOCUMENTS = {name: document(name) for name in DOCUMENT_NAMES}
