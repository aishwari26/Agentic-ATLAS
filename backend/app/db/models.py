import enum
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Boolean,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM as PG_ENUM
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _pg_enum(enum_cls: type[enum.Enum], name: str) -> PG_ENUM:
    """Create a PostgreSQL ENUM mapped to string enum values."""
    return PG_ENUM(
        enum_cls,
        name=name,
        values_callable=lambda cls: [member.value for member in cls],
        create_type=True,
    )


class UserRole(str, enum.Enum):
    EMPLOYEE = "employee"
    HR = "hr"
    ADMIN = "admin"


class DocumentDepartment(str, enum.Enum):
    HR = "hr"
    IT = "it"
    FINANCE = "finance"
    GENERAL = "general"


class DocumentStatus(str, enum.Enum):
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class MessageRole(str, enum.Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class MessageStatus(str, enum.Enum):
    COMPLETE = "complete"
    AWAITING_APPROVAL = "awaiting_approval"
    BLOCKED = "blocked"
    FAILED = "failed"


class MessageFeedback(str, enum.Enum):
    UP = "up"
    DOWN = "down"


class TraceRoute(str, enum.Enum):
    HR = "hr"
    IT = "it"
    FINANCE = "finance"
    GENERAL = "general"
    BLOCKED = "blocked"


class QueryComplexity(str, enum.Enum):
    SIMPLE = "simple"
    COMPLEX = "complex"


class ModelTierUsed(str, enum.Enum):
    SMALL = "small"
    LARGE = "large"
    CACHE = "cache"


class TraceStatus(str, enum.Enum):
    SUCCESS = "success"
    FAILED = "failed"
    NEEDS_APPROVAL = "needs_approval"
    BLOCKED = "blocked"


class TraceStepType(str, enum.Enum):
    PII_SCAN = "pii_scan"
    INJECTION_CHECK = "injection_check"
    CACHE_LOOKUP = "cache_lookup"
    ROUTE = "route"
    RETRIEVE = "retrieve"
    TOOL_CALL = "tool_call"
    GENERATE = "generate"
    VERIFY = "verify"
    RETRY = "retry"
    APPROVAL = "approval"
    RESPOND = "respond"


class TraceStepStatus(str, enum.Enum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    NEEDS_APPROVAL = "needs_approval"


class ModelCallTier(str, enum.Enum):
    SMALL = "small"
    LARGE = "large"
    EMBEDDING = "embedding"
    JUDGE = "judge"


class ApprovalActionType(str, enum.Enum):
    CREATE_TICKET = "create_ticket"
    RESET_PASSWORD = "reset_password"
    CHANGE_ACCESS = "change_access"
    APPROVE_REFUND = "approve_refund"


class RiskLevel(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ApprovalStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    FAILED = "failed"


class TicketCategory(str, enum.Enum):
    VPN = "vpn"
    PASSWORD = "password"
    LAPTOP = "laptop"
    SOFTWARE = "software"
    ACCESS = "access"
    OTHER = "other"


class TicketPriority(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TicketStatus(str, enum.Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"


class ReimbursementStatus(str, enum.Enum):
    SUBMITTED = "submitted"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    PAID = "paid"
    REJECTED = "rejected"


class SystemServiceName(str, enum.Enum):
    VPN = "vpn"
    EMAIL = "email"
    SSO = "sso"
    WIFI = "wifi"


class SystemServiceStatus(str, enum.Enum):
    OPERATIONAL = "operational"
    DEGRADED = "degraded"
    OUTAGE = "outage"


class EvaluationStatus(str, enum.Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class EvaluationCaseCategory(str, enum.Enum):
    HR = "hr"
    IT = "it"
    FINANCE = "finance"
    EDGE = "edge"
    INJECTION = "injection"
    PII = "pii"
    APPROVAL = "approval"
    OUT_OF_SCOPE = "out_of_scope"


class PIISourceType(str, enum.Enum):
    DOCUMENT = "document"
    QUERY = "query"
    CHUNK = "chunk"


class InjectionSource(str, enum.Enum):
    USER_INPUT = "user_input"
    RETRIEVED_DOCUMENT = "retrieved_document"
    TOOL_OUTPUT = "tool_output"
    MODEL_OUTPUT = "model_output"


class InjectionDetector(str, enum.Enum):
    RULE = "rule"
    LLM_JUDGE = "llm_judge"


class InjectionSeverity(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class InjectionAction(str, enum.Enum):
    BLOCKED = "blocked"
    SANITIZED = "sanitized"
    FLAGGED = "flagged"


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[UserRole] = mapped_column(_pg_enum(UserRole, "user_role"), nullable=False)
    department: Mapped[str | None] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    conversations: Mapped[list["Conversation"]] = relationship(back_populates="user")


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    department: Mapped[DocumentDepartment] = mapped_column(
        _pg_enum(DocumentDepartment, "document_department"), nullable=False, index=True
    )
    access_level: Mapped[str] = mapped_column(
        String(32), nullable=False, index=True, server_default=text("'internal'")
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    status: Mapped[DocumentStatus] = mapped_column(
        _pg_enum(DocumentStatus, "document_status"), nullable=False
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    pii_found_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    uploaded_by: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        Index(
            "ix_document_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_document_chunks_tsv_gin", "tsv", postgresql_using="gin"),
        Index("ix_document_chunks_document_id", "document_id", postgresql_using="btree"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    document_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_heading: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536), nullable=True)
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', coalesce(content, ''))", persisted=True),
        nullable=True,
    )
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    document: Mapped["Document"] = relationship(back_populates="chunks")


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    conversation_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[MessageRole] = mapped_column(
        _pg_enum(MessageRole, "message_role"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    trace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "traces.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_messages_trace_id",
        ),
        nullable=True,
    )
    status: Mapped[MessageStatus] = mapped_column(
        _pg_enum(MessageStatus, "message_status"),
        nullable=False,
        server_default=text("'complete'"),
    )
    feedback: Mapped[MessageFeedback | None] = mapped_column(
        _pg_enum(MessageFeedback, "message_feedback"), nullable=True
    )
    feedback_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    conversation: Mapped["Conversation"] = relationship(back_populates="messages")


class Trace(Base):
    __tablename__ = "traces"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    conversation_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    message_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("messages.id", ondelete="SET NULL", name="fk_traces_message_id"),
        nullable=True,
    )
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_query_redacted: Mapped[str] = mapped_column(Text, nullable=False)
    route: Mapped[TraceRoute] = mapped_column(
        _pg_enum(TraceRoute, "trace_route"), nullable=False, index=True
    )
    complexity: Mapped[QueryComplexity] = mapped_column(
        _pg_enum(QueryComplexity, "query_complexity"), nullable=False
    )
    model_tier_used: Mapped[ModelTierUsed] = mapped_column(
        _pg_enum(ModelTierUsed, "model_tier_used"), nullable=False
    )
    cache_hit: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    status: Mapped[TraceStatus] = mapped_column(
        _pg_enum(TraceStatus, "trace_status"), nullable=False, index=True
    )
    failed_step_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_latency_ms: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    total_prompt_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    total_completion_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    total_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    steps: Mapped[list["TraceStep"]] = relationship(
        back_populates="trace", cascade="all, delete-orphan"
    )


class TraceStep(Base):
    __tablename__ = "trace_steps"
    __table_args__ = (
        UniqueConstraint("trace_id", "step_number", name="uq_trace_steps_trace_step_number"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    trace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("traces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    step_number: Mapped[int] = mapped_column(Integer, nullable=False)
    step_type: Mapped[TraceStepType] = mapped_column(
        _pg_enum(TraceStepType, "trace_step_type"), nullable=False
    )
    agent_name: Mapped[str] = mapped_column(String(100), nullable=False)
    tool_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    input: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    output: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[TraceStepStatus] = mapped_column(
        _pg_enum(TraceStepStatus, "trace_step_status"), nullable=False
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    prompt_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    completion_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    trace: Mapped["Trace"] = relationship(back_populates="steps")


class ModelCall(Base):
    __tablename__ = "model_calls"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    trace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("traces.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    trace_step_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("trace_steps.id", ondelete="SET NULL"),
        nullable=True,
    )
    model_name: Mapped[str] = mapped_column(String(150), nullable=False)
    model_tier: Mapped[ModelCallTier] = mapped_column(
        _pg_enum(ModelCallTier, "model_call_tier"), nullable=False
    )
    prompt_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    completion_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, server_default=text("0")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    trace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("traces.id", ondelete="SET NULL"), nullable=True
    )
    conversation_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    requested_by_user: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    action_type: Mapped[ApprovalActionType] = mapped_column(
        _pg_enum(ApprovalActionType, "approval_action_type"), nullable=False
    )
    action_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    risk_level: Mapped[RiskLevel] = mapped_column(
        _pg_enum(RiskLevel, "risk_level"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[ApprovalStatus] = mapped_column(
        _pg_enum(ApprovalStatus, "approval_status"),
        nullable=False,
        server_default=text("'pending'"),
        index=True,
    )
    reviewed_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    ticket_number: Mapped[str] = mapped_column(
        String(32), unique=True, nullable=False, index=True
    )
    requester_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    summary: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[TicketCategory] = mapped_column(
        _pg_enum(TicketCategory, "ticket_category"), nullable=False
    )
    priority: Mapped[TicketPriority] = mapped_column(
        _pg_enum(TicketPriority, "ticket_priority"), nullable=False
    )
    status: Mapped[TicketStatus] = mapped_column(
        _pg_enum(TicketStatus, "ticket_status"),
        nullable=False,
        server_default=text("'open'"),
    )
    approval_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("approvals.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Reimbursement(Base):
    __tablename__ = "reimbursements"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    claim_id: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(8), nullable=False, server_default=text("'INR'")
    )
    status: Mapped[ReimbursementStatus] = mapped_column(
        _pg_enum(ReimbursementStatus, "reimbursement_status"), nullable=False
    )
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expected_payment_date: Mapped[date | None] = mapped_column(Date, nullable=True)


class SystemStatus(Base):
    __tablename__ = "system_status"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    service_name: Mapped[SystemServiceName] = mapped_column(
        _pg_enum(SystemServiceName, "system_service_name"), unique=True, nullable=False
    )
    status: Mapped[SystemServiceStatus] = mapped_column(
        _pg_enum(SystemServiceStatus, "system_service_status"), nullable=False
    )
    message: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Evaluation(Base):
    __tablename__ = "evaluations"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    run_name: Mapped[str] = mapped_column(String(200), nullable=False)
    dataset_name: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[EvaluationStatus] = mapped_column(
        _pg_enum(EvaluationStatus, "evaluation_status"),
        nullable=False,
        server_default=text("'running'"),
    )
    total_cases: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    passed_cases: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    routing_accuracy: Mapped[float | None] = mapped_column(Float, nullable=True)
    retrieval_recall_at5: Mapped[float | None] = mapped_column(Float, nullable=True)
    citation_accuracy: Mapped[float | None] = mapped_column(Float, nullable=True)
    answer_faithfulness: Mapped[float | None] = mapped_column(Float, nullable=True)
    task_success_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    approval_correctness: Mapped[float | None] = mapped_column(Float, nullable=True)
    injection_block_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    pii_redaction_recall: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p95_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    total_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    cases: Mapped[list["EvaluationCase"]] = relationship(
        back_populates="evaluation", cascade="all, delete-orphan"
    )


class EvaluationCase(Base):
    __tablename__ = "evaluation_cases"
    __table_args__ = (
        UniqueConstraint("evaluation_id", "case_id", name="uq_evaluation_cases_eval_case"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    evaluation_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("evaluations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    case_id: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[EvaluationCaseCategory] = mapped_column(
        _pg_enum(EvaluationCaseCategory, "evaluation_case_category"), nullable=False
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    expected_agent: Mapped[str | None] = mapped_column(String(50), nullable=True)
    expected_document: Mapped[str | None] = mapped_column(String(255), nullable=True)
    expected_answer_points: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    actual_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    actual_agent: Mapped[str | None] = mapped_column(String(50), nullable=True)
    actual_citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    retrieval_hit: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    routing_correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    citation_valid: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    faithfulness_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    passed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    judge_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    trace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("traces.id", ondelete="SET NULL"), nullable=True
    )
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)

    evaluation: Mapped["Evaluation"] = relationship(back_populates="cases")


class PIIFinding(Base):
    __tablename__ = "pii_findings"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    source_type: Mapped[PIISourceType] = mapped_column(
        _pg_enum(PIISourceType, "pii_source_type"), nullable=False
    )
    source_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    document_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    original_text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    redacted_token: Mapped[str] = mapped_column(String(64), nullable=False)
    start_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    end_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class InjectionEvent(Base):
    __tablename__ = "injection_events"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    trace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("traces.id", ondelete="SET NULL"), nullable=True
    )
    document_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[InjectionSource] = mapped_column(
        _pg_enum(InjectionSource, "injection_source"), nullable=False
    )
    detected_pattern: Mapped[str] = mapped_column(String(255), nullable=False)
    detector: Mapped[InjectionDetector] = mapped_column(
        _pg_enum(InjectionDetector, "injection_detector"), nullable=False
    )
    severity: Mapped[InjectionSeverity] = mapped_column(
        _pg_enum(InjectionSeverity, "injection_severity"), nullable=False
    )
    action_taken: Mapped[InjectionAction] = mapped_column(
        _pg_enum(InjectionAction, "injection_action"), nullable=False
    )
    snippet_redacted: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class CacheEntry(Base):
    __tablename__ = "cache_entries"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    cache_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    query_normalized: Mapped[str] = mapped_column(Text, nullable=False)
    department: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    model_used: Mapped[str] = mapped_column(String(150), nullable=False)
    document_versions: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536), nullable=True)
    route: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    model_tier: Mapped[str | None] = mapped_column(String(20), nullable=True)
    access_scope: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SecurityEvent(Base):
    __tablename__ = "security_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('pii', 'injection', 'rbac', 'policy')",
            name="ck_security_events_type",
        ),
        CheckConstraint(
            "severity IN ('low', 'medium', 'high')",
            name="ck_security_events_severity",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
        index=True,
    )
    trace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("traces.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    route: Mapped[str | None] = mapped_column(String(50), nullable=True)
    rule_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    detector: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action_taken: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default=text("'blocked'"),
    )
    detail: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
        server_default=text("''"),
    )
