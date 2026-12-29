from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.models import Trace, TraceStep, TraceStepStatus, TraceStepType


def list_traces(
    db: Session,
    *,
    limit: int = 50,
    route: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    step_counts = (
        select(
            TraceStep.trace_id.label("trace_id"),
            func.count(TraceStep.id).label("step_count"),
            func.count(TraceStep.id)
            .filter(TraceStep.status == TraceStepStatus.FAILED)
            .label("failed_steps_count"),
            func.count(TraceStep.id)
            .filter(TraceStep.step_type == TraceStepType.RETRY)
            .label("retry_count"),
        )
        .group_by(TraceStep.trace_id)
        .subquery()
    )

    stmt = (
        select(
            Trace,
            func.coalesce(step_counts.c.step_count, 0).label("step_count"),
            func.coalesce(step_counts.c.failed_steps_count, 0).label("failed_steps_count"),
            func.coalesce(step_counts.c.retry_count, 0).label("retry_count"),
        )
        .outerjoin(step_counts, Trace.id == step_counts.c.trace_id)
        .order_by(Trace.created_at.desc())
        .limit(max(1, min(limit, 200)))
    )
    if route:
        stmt = stmt.where(Trace.route == route.strip().lower())
    if status:
        stmt = stmt.where(Trace.status == status.strip().lower())

    rows = db.execute(stmt).all()
    items: list[dict[str, Any]] = []
    for trace, step_count, failed_steps_count, retry_count in rows:
        items.append(
            {
                "id": trace.id,
                "conversation_id": trace.conversation_id,
                "message_id": trace.message_id,
                "user_id": trace.user_id,
                "user_query_redacted": trace.user_query_redacted,
                "route": trace.route.value if hasattr(trace.route, "value") else str(trace.route),
                "complexity": (
                    trace.complexity.value
                    if hasattr(trace.complexity, "value")
                    else str(trace.complexity)
                ),
                "model_tier_used": (
                    trace.model_tier_used.value
                    if hasattr(trace.model_tier_used, "value")
                    else str(trace.model_tier_used)
                ),
                "cache_hit": trace.cache_hit,
                "status": trace.status.value if hasattr(trace.status, "value") else str(trace.status),
                "failed_step_number": trace.failed_step_number,
                "total_latency_ms": trace.total_latency_ms,
                "total_prompt_tokens": trace.total_prompt_tokens,
                "total_completion_tokens": trace.total_completion_tokens,
                "total_cost_usd": trace.total_cost_usd,
                "created_at": trace.created_at,
                "step_count": int(step_count or 0),
                "failed_steps_count": int(failed_steps_count or 0),
                "retry_count": int(retry_count or 0),
            }
        )
    return items


def get_trace_detail(db: Session, trace_id: UUID) -> dict[str, Any]:
    trace = db.get(Trace, trace_id)
    if trace is None:
        raise AppError(404, "TRACE_NOT_FOUND", "Trace not found.")

    steps = list(
        db.scalars(
            select(TraceStep)
            .where(TraceStep.trace_id == trace.id)
            .order_by(TraceStep.step_number.asc())
        ).all()
    )

    failed_steps_count = sum(1 for s in steps if s.status == TraceStepStatus.FAILED)
    retry_count = sum(1 for s in steps if s.step_type == TraceStepType.RETRY)

    return {
        "id": trace.id,
        "conversation_id": trace.conversation_id,
        "message_id": trace.message_id,
        "user_id": trace.user_id,
        "user_query_redacted": trace.user_query_redacted,
        "route": trace.route.value if hasattr(trace.route, "value") else str(trace.route),
        "complexity": (
            trace.complexity.value
            if hasattr(trace.complexity, "value")
            else str(trace.complexity)
        ),
        "model_tier_used": (
            trace.model_tier_used.value
            if hasattr(trace.model_tier_used, "value")
            else str(trace.model_tier_used)
        ),
        "cache_hit": trace.cache_hit,
        "status": trace.status.value if hasattr(trace.status, "value") else str(trace.status),
        "failed_step_number": trace.failed_step_number,
        "total_latency_ms": trace.total_latency_ms,
        "total_prompt_tokens": trace.total_prompt_tokens,
        "total_completion_tokens": trace.total_completion_tokens,
        "total_cost_usd": trace.total_cost_usd,
        "created_at": trace.created_at,
        "step_count": len(steps),
        "failed_steps_count": failed_steps_count,
        "retry_count": retry_count,
        "steps": [
            {
                "id": s.id,
                "trace_id": s.trace_id,
                "step_number": s.step_number,
                "step_type": s.step_type.value if hasattr(s.step_type, "value") else str(s.step_type),
                "agent_name": s.agent_name,
                "tool_name": s.tool_name,
                "input": s.input or {},
                "output": s.output or {},
                "status": s.status.value if hasattr(s.status, "value") else str(s.status),
                "error_message": s.error_message,
                "latency_ms": s.latency_ms,
                "prompt_tokens": s.prompt_tokens,
                "completion_tokens": s.completion_tokens,
                "cost_usd": s.cost_usd,
                "created_at": s.created_at,
            }
            for s in steps
        ],
    }
