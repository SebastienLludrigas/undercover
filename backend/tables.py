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

documents = Table(
    "documents",
    metadata,
    Column("document", String, primary_key=True),
    Column("version", String, nullable=False),
    Column("text", String, nullable=False),
)

setting_changes = Table(
    "setting_changes",
    metadata,
    Column("change_id", Integer, primary_key=True),
    Column("key", String, nullable=False),
    Column("value", JSON, nullable=False),
    Column("changed_by", String, nullable=False),
    Column("changed_at", String, nullable=False),
)

configuration_versions = Table(
    "configuration_versions",
    metadata,
    Column("version", Integer, primary_key=True, autoincrement=False),
    Column("instructions", String, nullable=False),
    Column("model", String, nullable=False),
    Column("reasoning_effort", String, nullable=False),
    Column("reason", String, nullable=False),
    Column("proposed_by", String, nullable=False),
    Column("approved_by", String, nullable=False),
    Column("approved_at", String, nullable=False),
    Column("based_on", Integer),
    Column("round_id", String),
    Column("status", String, nullable=False),
    Column("why", String),
)

rounds = Table(
    "rounds",
    metadata,
    Column("round_no", Integer, primary_key=True),
    Column("round_id", String, unique=True, nullable=False),
    Column("thread_id", String, nullable=False),
    Column("status", String, nullable=False),
    Column("stage", String, nullable=False),
    Column("recipe_version", Integer, nullable=False),
    Column("settings", JSON, nullable=False),
    Column("version", Integer),
    Column("reason", String),
    Column("held_out_before", JSON),
    Column("held_out_after", JSON),
    Column("verdict", String),
    Column("why", String),
    Column("started_by", String, nullable=False),
    Column("started_at", String, nullable=False),
    Column("finished_at", String),
    Column("stopped_by", String),
    Column("stop_reason", String),
    Column("heard_at", String),
)

proposals = Table(
    "proposals",
    metadata,
    Column("proposal_id", Integer, primary_key=True),
    Column("round_id", ForeignKey("rounds.round_id"), nullable=False),
    Column("kind", String, nullable=False),
    Column("content", JSON, nullable=False),
    Column("reason", String, nullable=False),
    Column("based_on", Integer, nullable=False),
    Column("status", String, nullable=False),
    Column("decided_by", String),
    Column("decided_at", String),
    Column("rejection", String),
)

recipe_versions = Table(
    "recipe_versions",
    metadata,
    Column("version", Integer, primary_key=True, autoincrement=False),
    Column("recipe", String, nullable=False),
    Column("reason", String, nullable=False),
    Column("proposed_by", String, nullable=False),
    Column("approved_by", String, nullable=False),
    Column("approved_at", String, nullable=False),
    Column("round_id", String),
)

improver_calls = Table(
    "improver_calls",
    metadata,
    Column("call_id", Integer, primary_key=True),
    Column("round_id", ForeignKey("rounds.round_id"), nullable=False),
    Column("model", String, nullable=False),
    Column("prompt_tokens", Integer, nullable=False),
    Column("completion_tokens", Integer, nullable=False),
    Column("cost", Float, nullable=False),
    Column("created_at", String, nullable=False),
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
    Column("version", ForeignKey("configuration_versions.version"), nullable=False),
    Column("eval_set", String),
    Column("tiny", Boolean),
    Column("status", String, nullable=False),
    Column("started_at", String, nullable=False),
    Column("finished_at", String),
    Column("summary", JSON),
    Column("round_id", ForeignKey("rounds.round_id")),
    Column("stop_reason", String),
    Column("heard_at", String),
)

agent_work = Table(
    "agent_work",
    metadata,
    Column("turn", Integer, primary_key=True, autoincrement=False),
    Column("taken_at", String),
)
"""One row, whose update holds the agent's one turn at work until its
transaction commits."""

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
    Column("resume_heard_at", String),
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
    Column("reason", String, nullable=False),
    Column("reference", String, nullable=False),
)

run_claims = Table(
    "run_claims",
    metadata,
    Column("run_id", ForeignKey("runs.run_id"), primary_key=True),
    Column("claim_id", ForeignKey("claims.claim_id"), primary_key=True),
    Column("position", Integer, nullable=False),
)

grades = Table(
    "grades",
    metadata,
    Column("claim_id", ForeignKey("claims.claim_id"), primary_key=True),
    Column("run_id", ForeignKey("runs.run_id"), nullable=False),
    Column("grade", Float),
    Column("letter", String),
    Column("same_grounds", Float),
    Column("same_section", Float),
    Column("cost", Float),
)

decisions = Table(
    "decisions",
    metadata,
    Column("claim_id", ForeignKey("claims.claim_id"), primary_key=True),
    Column("decision", String, nullable=False),
    Column("payout", Float, nullable=False),
    Column("section", String, nullable=False),
    Column("reason", String, nullable=False),
    Column("approval_limit", Float, nullable=False),
    Column("calculation", JSON(none_as_null=True)),
    Column("decided_by", String, nullable=False),
    Column("decided_at", String, nullable=False),
    Column("manual_version", String, nullable=False),
    Column("signed_off_by", String),
    Column("signed_off_at", String),
)

sent_back_decisions = Table(
    "sent_back_decisions",
    metadata,
    Column("sent_back_id", Integer, primary_key=True),
    Column("claim_id", ForeignKey("claims.claim_id"), nullable=False),
    Column("decision", String, nullable=False),
    Column("payout", Float, nullable=False),
    Column("section", String, nullable=False),
    Column("reason", String, nullable=False),
    Column("approval_limit", Float, nullable=False),
    Column("calculation", JSON(none_as_null=True)),
    Column("decided_by", String, nullable=False),
    Column("decided_at", String, nullable=False),
    Column("manual_version", String, nullable=False),
    Column("note", String, nullable=False),
    Column("sent_back_by", String, nullable=False),
    Column("sent_back_at", String, nullable=False),
)

payout_calculations = Table(
    "payout_calculations",
    metadata,
    Column("claim_id", ForeignKey("claims.claim_id"), primary_key=True),
    Column("attempt", Integer, primary_key=True, autoincrement=False),
    Column("calculation", JSON, nullable=False),
    Column("payout", Float, nullable=False),
    Column("calculated_at", String, nullable=False),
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

conversations = Table(
    "conversations",
    metadata,
    Column("conversation_no", Integer, primary_key=True),
    Column("conversation_id", String, nullable=False, unique=True),
    Column("handler_id", ForeignKey("handlers.handler_id"), nullable=False),
    Column("title", String, nullable=False),
    Column("started_at", String, nullable=False),
    Column("touched_at", String, nullable=False),
)

copilot_turns = Table(
    "copilot_turns",
    metadata,
    Column("turn_id", Integer, primary_key=True),
    Column(
        "conversation_id",
        ForeignKey("conversations.conversation_id"),
        nullable=False,
    ),
    Column("message", String, nullable=False),
    Column("status", String, nullable=False),
    Column("started_at", String, nullable=False),
    Column("working_since", String, nullable=False),
    Column("finished_at", String),
    Column("answer", String),
    Column("model_calls", Integer, nullable=False, default=0),
    Column("cost", Float, nullable=False, default=0.0),
    Column("seconds", Float, nullable=False, default=0.0),
    Column("confirmation", JSON(none_as_null=True)),
    Column("confirmation_answer", String),
    Column("canceled_because", String),
    Column("error", String),
)

copilot_steps = Table(
    "copilot_steps",
    metadata,
    Column("step_id", Integer, primary_key=True),
    Column("turn_id", ForeignKey("copilot_turns.turn_id"), nullable=False),
    Column("kind", String, nullable=False),
    Column("content", JSON, nullable=False),
    Column("created_at", String, nullable=False),
)
