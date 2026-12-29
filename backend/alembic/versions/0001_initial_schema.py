"""Initial Atlas v2.0 schema with pgvector, HNSW, and GIN indexes.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-21 00:00:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

user_role = postgresql.ENUM("employee", "admin", name="user_role", create_type=False)
document_department = postgresql.ENUM(
    "hr", "it", "finance", "general", name="document_department", create_type=False
)
document_status = postgresql.ENUM(
    "processing", "ready", "failed", name="document_status", create_type=False
)
message_role = postgresql.ENUM(
    "user", "assistant", "system", name="message_role", create_type=False
)
message_status = postgresql.ENUM(
    "complete", "awaiting_approval", "blocked", "failed", name="message_status", create_type=False
)
message_feedback = postgresql.ENUM("up", "down", name="message_feedback", create_type=False)
trace_route = postgresql.ENUM(
    "hr", "it", "finance", "general", "blocked", name="trace_route", create_type=False
)
query_complexity = postgresql.ENUM(
    "simple", "complex", name="query_complexity", create_type=False
)
model_tier_used = postgresql.ENUM(
    "small", "large", "cache", name="model_tier_used", create_type=False
)
trace_status = postgresql.ENUM(
    "success", "failed", "needs_approval", "blocked", name="trace_status", create_type=False
)
trace_step_type = postgresql.ENUM(
    "pii_scan",
    "injection_check",
    "cache_lookup",
    "route",
    "retrieve",
    "tool_call",
    "generate",
    "verify",
    "retry",
    "approval",
    "respond",
    name="trace_step_type",
    create_type=False,
)
trace_step_status = postgresql.ENUM(
    "passed", "failed", "skipped", "needs_approval", name="trace_step_status", create_type=False
)
model_call_tier = postgresql.ENUM(
    "small", "large", "embedding", "judge", name="model_call_tier", create_type=False
)
approval_action_type = postgresql.ENUM(
    "create_ticket",
    "reset_password",
    "change_access",
    "approve_refund",
    name="approval_action_type",
    create_type=False,
)
risk_level = postgresql.ENUM("low", "medium", "high", name="risk_level", create_type=False)
approval_status = postgresql.ENUM(
    "pending", "approved", "rejected", "executed", "failed", name="approval_status", create_type=False
)
ticket_category = postgresql.ENUM(
    "vpn", "password", "laptop", "software", "access", "other", name="ticket_category", create_type=False
)
ticket_priority = postgresql.ENUM(
    "low", "medium", "high", name="ticket_priority", create_type=False
)
ticket_status = postgresql.ENUM(
    "open", "in_progress", "resolved", name="ticket_status", create_type=False
)
reimbursement_status = postgresql.ENUM(
    "submitted",
    "under_review",
    "approved",
    "paid",
    "rejected",
    name="reimbursement_status",
    create_type=False,
)
system_service_name = postgresql.ENUM(
    "vpn", "email", "sso", "wifi", name="system_service_name", create_type=False
)
system_service_status = postgresql.ENUM(
    "operational", "degraded", "outage", name="system_service_status", create_type=False
)
evaluation_status = postgresql.ENUM(
    "running", "completed", "failed", name="evaluation_status", create_type=False
)
evaluation_case_category = postgresql.ENUM(
    "hr",
    "it",
    "finance",
    "edge",
    "injection",
    "pii",
    "approval",
    "out_of_scope",
    name="evaluation_case_category",
    create_type=False,
)
pii_source_type = postgresql.ENUM(
    "document", "query", "chunk", name="pii_source_type", create_type=False
)
injection_source = postgresql.ENUM(
    "user_input",
    "retrieved_document",
    "tool_output",
    "model_output",
    name="injection_source",
    create_type=False,
)
injection_detector = postgresql.ENUM(
    "rule", "llm_judge", name="injection_detector", create_type=False
)
injection_severity = postgresql.ENUM(
    "low", "medium", "high", name="injection_severity", create_type=False
)
injection_action = postgresql.ENUM(
    "blocked", "sanitized", "flagged", name="injection_action", create_type=False
)

ALL_ENUMS = (
    user_role,
    document_department,
    document_status,
    message_role,
    message_status,
    message_feedback,
    trace_route,
    query_complexity,
    model_tier_used,
    trace_status,
    trace_step_type,
    trace_step_status,
    model_call_tier,
    approval_action_type,
    risk_level,
    approval_status,
    ticket_category,
    ticket_priority,
    ticket_status,
    reimbursement_status,
    system_service_name,
    system_service_status,
    evaluation_status,
    evaluation_case_category,
    pii_source_type,
    injection_source,
    injection_detector,
    injection_severity,
    injection_action,
)


def upgrade() -> None:
    bind = op.get_bind()
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    for pg_enum in ALL_ENUMS:
        pg_enum.create(bind, checkfirst=True)

    op.create_table(
        "users",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("hashed_password", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("role", user_role, nullable=False),
        sa.Column("department", sa.String(length=100), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "documents",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("department", document_department, nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("status", document_status, nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("page_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("pii_found_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("uploaded_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["uploaded_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_documents"),
    )
    op.create_index("ix_documents_title", "documents", ["title"], unique=False)
    op.create_index("ix_documents_department", "documents", ["department"], unique=False)

    op.create_table(
        "document_chunks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("section_heading", sa.Text(), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(1536), nullable=True),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('english', coalesce(content, ''))", persisted=True),
            nullable=True,
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_document_chunks"),
    )
    op.create_index(
        "ix_document_chunks_embedding_hnsw",
        "document_chunks",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_document_chunks_tsv_gin",
        "document_chunks",
        ["tsv"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_document_chunks_document_id",
        "document_chunks",
        ["document_id"],
        unique=False,
        postgresql_using="btree",
    )

    op.create_table(
        "conversations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_conversations"),
    )
    op.create_index("ix_conversations_user_id", "conversations", ["user_id"], unique=False)

    op.create_table(
        "messages",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", message_role, nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "citations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("trace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", message_status, server_default=sa.text("'complete'"), nullable=False),
        sa.Column("feedback", message_feedback, nullable=True),
        sa.Column("feedback_comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_messages"),
    )
    op.create_index("ix_messages_conversation_id", "messages", ["conversation_id"], unique=False)

    op.create_table(
        "traces",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_query_redacted", sa.Text(), nullable=False),
        sa.Column("route", trace_route, nullable=False),
        sa.Column("complexity", query_complexity, nullable=False),
        sa.Column("model_tier_used", model_tier_used, nullable=False),
        sa.Column("cache_hit", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("status", trace_status, nullable=False),
        sa.Column("failed_step_number", sa.Integer(), nullable=True),
        sa.Column("total_latency_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "total_prompt_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "total_completion_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "total_cost_usd",
            sa.Numeric(precision=12, scale=6),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["message_id"], ["messages.id"], name="fk_traces_message_id", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_traces"),
    )
    op.create_index("ix_traces_conversation_id", "traces", ["conversation_id"], unique=False)
    op.create_index("ix_traces_user_id", "traces", ["user_id"], unique=False)
    op.create_index("ix_traces_route", "traces", ["route"], unique=False)
    op.create_index("ix_traces_status", "traces", ["status"], unique=False)
    op.create_index("ix_traces_created_at", "traces", ["created_at"], unique=False)

    op.create_foreign_key(
        "fk_messages_trace_id",
        "messages",
        "traces",
        ["trace_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "trace_steps",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("trace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_number", sa.Integer(), nullable=False),
        sa.Column("step_type", trace_step_type, nullable=False),
        sa.Column("agent_name", sa.String(length=100), nullable=False),
        sa.Column("tool_name", sa.String(length=100), nullable=True),
        sa.Column(
            "input",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "output",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", trace_step_status, nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "cost_usd",
            sa.Numeric(precision=12, scale=6),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["trace_id"], ["traces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_trace_steps"),
        sa.UniqueConstraint("trace_id", "step_number", name="uq_trace_steps_trace_step_number"),
    )
    op.create_index("ix_trace_steps_trace_id", "trace_steps", ["trace_id"], unique=False)

    op.create_table(
        "model_calls",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("trace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("trace_step_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("model_name", sa.String(length=150), nullable=False),
        sa.Column("model_tier", model_call_tier, nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "cost_usd",
            sa.Numeric(precision=12, scale=6),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("latency_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["trace_id"], ["traces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["trace_step_id"], ["trace_steps.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_model_calls"),
    )
    op.create_index("ix_model_calls_trace_id", "model_calls", ["trace_id"], unique=False)
    op.create_index("ix_model_calls_created_at", "model_calls", ["created_at"], unique=False)

    op.create_table(
        "approvals",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("trace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("requested_by_user", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action_type", approval_action_type, nullable=False),
        sa.Column(
            "action_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("risk_level", risk_level, nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", approval_status, server_default=sa.text("'pending'"), nullable=False),
        sa.Column("reviewed_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requested_by_user"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["trace_id"], ["traces.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_approvals"),
    )
    op.create_index("ix_approvals_status", "approvals", ["status"], unique=False)

    op.create_table(
        "tickets",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("ticket_number", sa.String(length=32), nullable=False),
        sa.Column("requester_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("summary", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("category", ticket_category, nullable=False),
        sa.Column("priority", ticket_priority, nullable=False),
        sa.Column("status", ticket_status, server_default=sa.text("'open'"), nullable=False),
        sa.Column("approval_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["approval_id"], ["approvals.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["requester_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_tickets"),
        sa.UniqueConstraint("approval_id", name="uq_tickets_approval_id"),
        sa.UniqueConstraint("ticket_number", name="uq_tickets_ticket_number"),
    )
    op.create_index("ix_tickets_ticket_number", "tickets", ["ticket_number"], unique=True)

    op.create_table(
        "reimbursements",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("claim_id", sa.String(length=32), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=8), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("status", reimbursement_status, nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expected_payment_date", sa.Date(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_reimbursements"),
        sa.UniqueConstraint("claim_id", name="uq_reimbursements_claim_id"),
    )
    op.create_index("ix_reimbursements_claim_id", "reimbursements", ["claim_id"], unique=True)
    op.create_index("ix_reimbursements_user_id", "reimbursements", ["user_id"], unique=False)

    op.create_table(
        "system_status",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("service_name", system_service_name, nullable=False),
        sa.Column("status", system_service_status, nullable=False),
        sa.Column("message", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_system_status"),
        sa.UniqueConstraint("service_name", name="uq_system_status_service_name"),
    )

    op.create_table(
        "evaluations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("run_name", sa.String(length=200), nullable=False),
        sa.Column("dataset_name", sa.String(length=100), nullable=False),
        sa.Column(
            "status", evaluation_status, server_default=sa.text("'running'"), nullable=False
        ),
        sa.Column("total_cases", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("passed_cases", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("routing_accuracy", sa.Float(), nullable=True),
        sa.Column("retrieval_recall_at5", sa.Float(), nullable=True),
        sa.Column("citation_accuracy", sa.Float(), nullable=True),
        sa.Column("answer_faithfulness", sa.Float(), nullable=True),
        sa.Column("task_success_rate", sa.Float(), nullable=True),
        sa.Column("approval_correctness", sa.Float(), nullable=True),
        sa.Column("injection_block_rate", sa.Float(), nullable=True),
        sa.Column("pii_redaction_recall", sa.Float(), nullable=True),
        sa.Column("avg_latency_ms", sa.Float(), nullable=True),
        sa.Column("p95_latency_ms", sa.Float(), nullable=True),
        sa.Column("avg_cost_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("total_cost_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column(
            "config_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_evaluations"),
    )

    op.create_table(
        "evaluation_cases",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("evaluation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_id", sa.Text(), nullable=False),
        sa.Column("category", evaluation_case_category, nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("expected_agent", sa.String(length=50), nullable=True),
        sa.Column("expected_document", sa.String(length=255), nullable=True),
        sa.Column(
            "expected_answer_points",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("actual_answer", sa.Text(), nullable=True),
        sa.Column("actual_agent", sa.String(length=50), nullable=True),
        sa.Column(
            "actual_citations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("retrieval_hit", sa.Boolean(), nullable=True),
        sa.Column("routing_correct", sa.Boolean(), nullable=True),
        sa.Column("citation_valid", sa.Boolean(), nullable=True),
        sa.Column("faithfulness_score", sa.Float(), nullable=True),
        sa.Column("passed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("judge_notes", sa.Text(), nullable=True),
        sa.Column("trace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.ForeignKeyConstraint(["evaluation_id"], ["evaluations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["trace_id"], ["traces.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_evaluation_cases"),
        sa.UniqueConstraint("evaluation_id", "case_id", name="uq_evaluation_cases_eval_case"),
    )
    op.create_index(
        "ix_evaluation_cases_evaluation_id",
        "evaluation_cases",
        ["evaluation_id"],
        unique=False,
    )

    op.create_table(
        "pii_findings",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("source_type", pii_source_type, nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("original_text_hash", sa.String(length=64), nullable=False),
        sa.Column("redacted_token", sa.String(length=64), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_pii_findings"),
    )
    op.create_index("ix_pii_findings_document_id", "pii_findings", ["document_id"], unique=False)

    op.create_table(
        "injection_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("trace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source", injection_source, nullable=False),
        sa.Column("detected_pattern", sa.String(length=255), nullable=False),
        sa.Column("detector", injection_detector, nullable=False),
        sa.Column("severity", injection_severity, nullable=False),
        sa.Column("action_taken", injection_action, nullable=False),
        sa.Column("snippet_redacted", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["trace_id"], ["traces.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_injection_events"),
    )
    op.create_index(
        "ix_injection_events_created_at", "injection_events", ["created_at"], unique=False
    )

    op.create_table(
        "cache_entries",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("cache_key", sa.String(length=255), nullable=False),
        sa.Column("query_normalized", sa.Text(), nullable=False),
        sa.Column("department", sa.String(length=50), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column(
            "citations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("model_used", sa.String(length=150), nullable=False),
        sa.Column(
            "document_versions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("hit_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_cache_entries"),
        sa.UniqueConstraint("cache_key", name="uq_cache_entries_cache_key"),
    )
    op.create_index("ix_cache_entries_department", "cache_entries", ["department"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()

    op.drop_table("cache_entries")
    op.drop_table("injection_events")
    op.drop_table("pii_findings")
    op.drop_table("evaluation_cases")
    op.drop_table("evaluations")
    op.drop_table("system_status")
    op.drop_table("reimbursements")
    op.drop_table("tickets")
    op.drop_table("approvals")
    op.drop_table("model_calls")
    op.drop_table("trace_steps")

    op.drop_constraint("fk_messages_trace_id", "messages", type_="foreignkey")
    op.drop_table("traces")
    op.drop_table("messages")
    op.drop_table("conversations")
    op.drop_table("document_chunks")
    op.drop_table("documents")
    op.drop_table("users")

    for pg_enum in reversed(ALL_ENUMS):
        pg_enum.drop(bind, checkfirst=True)
