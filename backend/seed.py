"""Build the UnderCover database from the business data in data/."""

import json
from pathlib import Path
from typing import Any

from backend.db import ROOT, SCHEMA, connect, db_path, encode

DATA = ROOT / "data"

INSERTS = {
    "handlers": "INSERT INTO handlers VALUES "
    "(:handler_id, :name, :role, :email, :can_approve_over_limit)",
    "customers": "INSERT INTO customers VALUES (:customer_id, :name, :email, :phone, "
    ":date_of_birth, :address, :customer_since, :previous_claims)",
    "policies": "INSERT INTO policies VALUES (:policy_id, :customer_id, :plan, "
    ":add_ons, :purchased_on, :sold_through, :trip, :travelers, :status)",
    "claims": "INSERT INTO claims VALUES (:claim_id, :policy_id, :customer_id, "
    ":claim_type, :submitted_on, :incident_date, :incident_location, :summary, "
    ":story, :items, :amount_claimed, :documents, :status, :thread_id, :run_id, "
    ":attempts)",
}

CLAIM_STATUS = {"open": "waiting"}


def load(name: str) -> Any:
    """Read one JSON file from data/."""
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def records() -> dict[str, list[dict[str, Any]]]:
    """Read the handlers, customers, policies and claims, ready for the queue."""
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
    return {
        "handlers": load("handlers.json"),
        "customers": load("customers.json"),
        "policies": load("policies.json"),
        "claims": claims,
    }


def settings() -> list[dict[str, str]]:
    """Read the company settings, the plans, the policy wording and the claims manual
    as key and JSON value."""
    values = {
        **load("company.json"),
        "plans": load("plans.json"),
        "policy_wording": (DATA / "policy_wording.md").read_text(encoding="utf-8"),
        "claims_manual": (DATA / "claims_manual.md").read_text(encoding="utf-8"),
    }
    return [{"key": key, "value": json.dumps(value)} for key, value in values.items()]


def seed(path: Path) -> dict[str, int]:
    """Rebuild the database at path and return the number of records of each kind."""
    path.unlink(missing_ok=True)
    tables = records()
    db = connect(path)
    with db:
        db.executescript(SCHEMA)
        db.executemany("INSERT INTO settings VALUES (:key, :value)", settings())
        for table, rows in tables.items():
            db.executemany(INSERTS[table], [encode(row) for row in rows])
    db.close()
    return {table: len(rows) for table, rows in tables.items()}


def main() -> None:
    """Rebuild the database and say what it holds."""
    path = db_path()
    counts = seed(path)
    print(
        f"Seeded {counts['claims']} claims, {counts['policies']} policies, "
        f"{counts['customers']} customers and {counts['handlers']} handlers "
        f"into {path.name}"
    )


if __name__ == "__main__":
    main()
