"""The UnderCover tables, the same on SQLite and Postgres."""

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
)

metadata = MetaData()

settings = Table(
    "settings",
    metadata,
    Column("key", String, primary_key=True),
    Column("value", JSON, nullable=False),
)

handlers = Table(
    "handlers",
    metadata,
    Column("handler_id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("role", String, nullable=False),
    Column("email", String, nullable=False),
    Column("can_approve_over_limit", Boolean, nullable=False),
)

customers = Table(
    "customers",
    metadata,
    Column("customer_id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("email", String, nullable=False),
    Column("phone", String, nullable=False),
    Column("date_of_birth", String, nullable=False),
    Column("address", JSON, nullable=False),
    Column("customer_since", String, nullable=False),
    Column("previous_claims", JSON, nullable=False),
)

policies = Table(
    "policies",
    metadata,
    Column("policy_id", String, primary_key=True),
    Column("customer_id", ForeignKey("customers.customer_id"), nullable=False),
    Column("plan", String, nullable=False),
    Column("add_ons", JSON, nullable=False),
    Column("purchased_on", String, nullable=False),
    Column("sold_through", String, nullable=False),
    Column("trip", JSON, nullable=False),
    Column("travelers", JSON, nullable=False),
    Column("status", String, nullable=False),
)

runs = Table(
    "runs",
    metadata,
    Column("run_no", Integer, primary_key=True),
    Column("run_id", String, unique=True, nullable=False),
    Column("kind", String, nullable=False),
    Column("n", Integer, nullable=False),
    Column("model", String, nullable=False),
    Column("reasoning_effort", String, nullable=False),
    Column("eval_set", String),
    Column("tiny", Boolean),
    Column("status", String, nullable=False),
    Column("started_at", String, nullable=False),
    Column("finished_at", String),
    Column("summary", JSON),
)

claims = Table(
    "claims",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("policy_id", ForeignKey("policies.policy_id"), nullable=False),
    Column("customer_id", ForeignKey("customers.customer_id"), nullable=False),
    Column("claim_type", String, nullable=False),
    Column("submitted_on", String, nullable=False),
    Column("incident_date", String, nullable=False),
    Column("incident_location", String, nullable=False),
    Column("summary", String, nullable=False),
    Column("story", String, nullable=False),
    Column("items", JSON, nullable=False),
    Column("amount_claimed", Float, nullable=False),
    Column("documents", JSON, nullable=False),
    Column("status", String, nullable=False),
    Column("thread_id", String),
    Column("run_id", ForeignKey("runs.run_id")),
    Column("attempts", Integer, nullable=False),
    Column("copy_of", String),
)

held_out_claims = Table(
    "held_out_claims",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("policy_id", ForeignKey("policies.policy_id"), nullable=False),
    Column("customer_id", ForeignKey("customers.customer_id"), nullable=False),
    Column("claim_type", String, nullable=False),
    Column("submitted_on", String, nullable=False),
    Column("incident_date", String, nullable=False),
    Column("incident_location", String, nullable=False),
    Column("summary", String, nullable=False),
    Column("story", String, nullable=False),
    Column("items", JSON, nullable=False),
    Column("amount_claimed", Float, nullable=False),
    Column("documents", JSON, nullable=False),
)

handler_decisions = Table(
    "handler_decisions",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("eval_set", String, nullable=False),
    Column("decision", String, nullable=False),
    Column("payout", Float, nullable=False),
    Column("tiny", Boolean, nullable=False),
)

run_claims = Table(
    "run_claims",
    metadata,
    Column("run_id", ForeignKey("runs.run_id"), primary_key=True),
    Column("claim_id", ForeignKey("claims.claim_id"), primary_key=True),
    Column("position", Integer, nullable=False),
)

decisions = Table(
    "decisions",
    metadata,
    Column("claim_id", ForeignKey("claims.claim_id"), primary_key=True),
    Column("decision", String, nullable=False),
    Column("payout", Float, nullable=False),
    Column("section", String, nullable=False),
    Column("reason", String, nullable=False),
    Column("decided_at", String, nullable=False),
    Column("signed_off_by", String),
    Column("signed_off_at", String),
)

payments = Table(
    "payments",
    metadata,
    Column("claim_id", ForeignKey("claims.claim_id"), primary_key=True),
    Column("amount", Float, nullable=False),
    Column("paid_at", String, nullable=False),
    Column("signed_off_by", String),
    Column("signed_off_at", String),
)

steps = Table(
    "steps",
    metadata,
    Column("step_id", Integer, primary_key=True),
    Column("claim_id", ForeignKey("claims.claim_id"), nullable=False),
    Column("kind", String, nullable=False),
    Column("content", String, nullable=False),
    Column("created_at", String, nullable=False),
)

model_calls = Table(
    "model_calls",
    metadata,
    Column("model_call_id", Integer, primary_key=True),
    Column("claim_id", ForeignKey("claims.claim_id"), nullable=False),
    Column("run_id", ForeignKey("runs.run_id")),
    Column("model", String, nullable=False),
    Column("prompt_tokens", Integer, nullable=False),
    Column("completion_tokens", Integer, nullable=False),
    Column("cost", Float, nullable=False),
    Column("created_at", String, nullable=False),
)

work_times = Table(
    "work_times",
    metadata,
    Column("work_time_id", Integer, primary_key=True),
    Column("claim_id", ForeignKey("claims.claim_id"), nullable=False),
    Column("run_id", ForeignKey("runs.run_id")),
    Column("started_at", String, nullable=False),
    Column("seconds", Float, nullable=False),
)
