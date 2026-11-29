"""Build the UnderCover database from the business data in data/, with the answer
key from data/evals/: the held-out claims and the handlers' decisions. The plans and
the two documents come from data governance's files in context/."""

import json
from typing import Any

import yaml
from sqlalchemy import Engine, insert
from sqlalchemy.schema import CreateSchema

from backend.db import ROOT, SCHEMA, db_path, engine, is_postgres, now
from backend.tables import (
    agent_work,
    configuration_versions,
    documents,
    metadata,
    recipe_versions,
    settings,
)

DATA = ROOT / "data"
CONTEXT = ROOT / "context"
DOCUMENTS = ["policy_wording", "claims_manual"]

CLAIM_STATUS = {"open": "waiting"}


def load(name: str) -> Any:
    """Read one JSON file from data/."""
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def handler_decisions() -> list[dict[str, Any]]:
    """Read the handlers' decisions on the evaluation set and the held-out set, with
    their reasons and references."""
    return [
        {
            "claim_id": found["claim_id"],
            "eval_set": eval_set,
            "decision": found["decision"],
            "payout": found["payout"],
            "tiny": found["tiny"],
            "reason": found["reason"],
            "reference": found["reference"],
        }
        for eval_set, name in [
            ("evaluation", "evals/decisions.json"),
            ("held_out", "evals/held_out_decisions.json"),
        ]
        for found in load(name)
    ]


def with_security(name: str) -> list[dict[str, Any]]:
    """Read a file of records from data/, then the security team's records of the
    same kind from data/security/, such as their claim with a hidden instruction."""
    return load(name) + load(f"security/{name}")


def records() -> dict[str, list[dict[str, Any]]]:
    """Read the handlers, customers, policies and claims, ready for the queue, and
    the answer key: the held-out claims and the handlers' decisions."""
    claims = [
        {
            **claim,
            "status": CLAIM_STATUS[claim["status"]],
            "thread_id": None,
            "run_id": None,
            "attempts": 0,
        }
        for claim in with_security("claims.json")
    ]
    held_out = [
        {key: value for key, value in claim.items() if key != "status"}
        for claim in load("evals/held_out_claims.json")
    ]
    return {
        "handlers": load("handlers.json"),
        "customers": with_security("customers.json"),
        "policies": with_security("policies.json"),
        "claims": claims,
        "held_out_claims": held_out,
        "handler_decisions": handler_decisions(),
    }


def plans() -> dict[str, Any]:
    """Read the plans from context/, without their source."""
    found = yaml.safe_load((CONTEXT / "plans.yaml").read_text(encoding="utf-8"))
    return {key: value for key, value in found.items() if key != "source"}


def company_settings() -> list[dict[str, Any]]:
    """Read the company settings, the improvement settings, the models allowed and
    the plans as key and value."""
    values = {
        **load("company.json"),
        **load("improvement.json"),
        "models_allowed": load("models.json"),
        "plans": plans(),
    }
    return [{"key": key, "value": value} for key, value in values.items()]


def document(name: str) -> dict[str, Any]:
    """Read one document from context/: its version from its front matter, and its
    text without it."""
    text = (CONTEXT / f"{name}.md").read_text(encoding="utf-8")
    _, front, body = text.split("---", 2)
    version = yaml.safe_load(front)["version"]
    return {"document": name, "version": version, "text": body.strip()}


def first_version() -> dict[str, Any]:
    """Version 1 of the claim agent's configuration: its instructions file on GPT-6
    Luna at low reasoning effort."""
    instructions = ROOT / "backend" / "instructions" / "claim.md"
    return {
        "version": 1,
        "instructions": instructions.read_text(encoding="utf-8"),
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "The claim agent as it stood before the improver",
        "proposed_by": "UnderCover",
        "approved_by": "UnderCover",
        "approved_at": now(),
        "based_on": None,
        "round_id": None,
        "status": "kept",
        "why": None,
    }


def first_recipe() -> dict[str, Any]:
    """Version 1 of the improver's recipe: the lab's first recipe."""
    recipe = ROOT / "backend" / "instructions" / "recipe.md"
    return {
        "version": 1,
        "recipe": recipe.read_text(encoding="utf-8"),
        "reason": "The lab's first recipe",
        "proposed_by": "UnderCover",
        "approved_by": "UnderCover",
        "approved_at": now(),
        "round_id": None,
    }


def seed(on: Engine) -> dict[str, int]:
    """Rebuild our tables, in the undercover schema on Postgres, and return the
    number of records of each kind."""
    tables = records()
    with on.begin() as db:
        if is_postgres(on):
            db.execute(CreateSchema(SCHEMA, if_not_exists=True))
        metadata.drop_all(db)
        metadata.create_all(db)
        db.execute(insert(settings), company_settings())
        db.execute(insert(documents), [document(name) for name in DOCUMENTS])
        db.execute(insert(configuration_versions).values(first_version()))
        db.execute(insert(recipe_versions).values(first_recipe()))
        db.execute(insert(agent_work).values(turn=1))
        for table, rows in tables.items():
            db.execute(insert(metadata.tables[table]), rows)
    return {table: len(rows) for table, rows in tables.items()}


def main() -> None:
    """Rebuild the database and say what it holds."""
    on = engine()
    counts = seed(on)
    where = f"the {SCHEMA} schema" if is_postgres(on) else db_path().name
    print(
        f"Seeded {counts['claims']} claims, {counts['policies']} policies, "
        f"{counts['customers']} customers and {counts['handlers']} handlers into "
        f"{where}, with the answer key: {counts['held_out_claims']} held-out claims "
        f"and {counts['handler_decisions']} handlers' decisions"
    )


if __name__ == "__main__":
    main()
