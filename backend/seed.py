"""Build the UnderCover database from the business data in data/, with the answer
key from data/evals/: the held-out claims and the handlers' decisions."""

import json
from typing import Any

from sqlalchemy import Engine, insert
from sqlalchemy.schema import CreateSchema

from backend.db import ROOT, SCHEMA, db_path, engine, is_postgres
from backend.tables import metadata, settings

DATA = ROOT / "data"

CLAIM_STATUS = {"open": "waiting"}


def load(name: str) -> Any:
    """Read one JSON file from data/."""
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def handler_decisions() -> list[dict[str, Any]]:
    """Read the handlers' decisions on the evaluation set and the held-out set."""
    return [
        {
            "claim_id": found["claim_id"],
            "eval_set": eval_set,
            "decision": found["decision"],
            "payout": found["payout"],
            "tiny": found["tiny"],
        }
        for eval_set, name in [
            ("evaluation", "evals/decisions.json"),
            ("held_out", "evals/held_out_decisions.json"),
        ]
        for found in load(name)
    ]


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
        for claim in load("claims.json")
    ]
    held_out = [
        {key: value for key, value in claim.items() if key != "status"}
        for claim in load("evals/held_out_claims.json")
    ]
    return {
        "handlers": load("handlers.json"),
        "customers": load("customers.json"),
        "policies": load("policies.json"),
        "claims": claims,
        "held_out_claims": held_out,
        "handler_decisions": handler_decisions(),
    }


def company_settings() -> list[dict[str, Any]]:
    """Read the company settings, the plans, the policy wording and the claims manual
    as key and value."""
    values = {
        **load("company.json"),
        "plans": load("plans.json"),
        "policy_wording": (DATA / "policy_wording.md").read_text(encoding="utf-8"),
        "claims_manual": (DATA / "claims_manual.md").read_text(encoding="utf-8"),
    }
    return [{"key": key, "value": value} for key, value in values.items()]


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
