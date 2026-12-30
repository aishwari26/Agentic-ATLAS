from app.services.pii import redact_for_logs
import json
import logging
import re
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.rag_agent import GeneralRAGAgent, RAGDraftResult
from app.agents.verification_agent import VerificationAgent, VerificationResult
from app.config import Settings
from app.core.errors import AppError
from app.db.models import Conversation, Message, Trace, TraceStep
from app.db.session import SessionLocal
from app.services.llm import LLMClient, get_large_llm_client, get_small_llm_client
from app.services.retrieval import retrieve_chunks

logger = logging.getLogger(__name__)


def format_sse(payload: dict[str, Any]) -> str:
    """Section 11: text/event-stream where each event is JSON carrying a 'type' field."""
    return f"data: {json.dumps(payload, default=str)}\n\n"


def sse_status(step: str, detail: str) -> dict[str, Any]:
    return {"type": "status", "step": step, "detail": detail}


def sse_token(text: str) -> dict[str, Any]:
    return {"type": "token", "text": text}


def sse_citations(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "citations", "items": items}


def sse_done(
    *,
    trace_id: UUID,
    message_id: UUID,
    model_tier: str,
    cache_hit: bool,
    cost_usd: Decimal,
    latency_ms: int,
    status: str = "complete",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": "done",
        "trace_id": str(trace_id),
        "message_id": str(message_id),
        "model_tier": model_tier,
        "cache_hit": cache_hit,
        "cost_usd": float(cost_usd),
        "latency_ms": latency_ms,
    }
    if status != "complete":
        payload["status"] = status
    return payload


def sse_error(message: str) -> dict[str, Any]:
    return {"type": "error", "message": message}


def chunk_text_for_sse(text: str) -> list[str]:
    """Split text into word+whitespace tokens; joining reproduces text identically."""
    if not text:
        return []
    return re.findall(r"\S+\s*|\s+", text)


def _make_title(query: str) -> str:
    cleaned = re.sub(r"\s+", " ", query.strip())
    return cleaned if len(cleaned) <= 60 else cleaned[:57].rstrip() + "..."


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def get_owned_conversation(db: Session, conversation_id: UUID, user_id: UUID) -> Conversation:
    conv = db.execute(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    ).scalar_one_or_none()
    if conv is None:
        raise AppError(404, "CONVERSATION_NOT_FOUND", "Conversation not found.")
    return conv


def list_user_conversations(db: Session, user_id: UUID, limit: int = 50) -> list[Conversation]:
    rows = db.execute(
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    ).scalars().all()
    return list(rows)


def list_conversation_messages(db: Session, conversation_id: UUID) -> list[Message]:
    rows = db.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc())
    ).scalars().all()
    return list(rows)


def load_recent_history(db: Session, conversation_id: UUID, limit: int = 6) -> list[dict[str, str]]:
    rows = db.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    ).scalars().all()
    rows = list(reversed(rows))
    return [{"role": m.role, "content": m.content} for m in rows if m.role in ("user", "assistant")]


def save_message_feedback(
    db: Session,
    *,
    user_id: UUID,
    message_id: UUID,
    feedback: str,
    comment: str | None,
) -> Message:
    msg = db.execute(
        select(Message)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Message.id == message_id, Conversation.user_id == user_id)
    ).scalar_one_or_none()
    if msg is None:
        raise AppError(404, "MESSAGE_NOT_FOUND", "Message not found.")
    msg.feedback = feedback
    msg.feedback_comment = comment
    db.commit()
    db.refresh(msg)
    return msg


def _create_step(
    db: Session,
    *,
    trace_id: UUID,
    step_number: int,
    step_type: str,
    agent_name: str,
    input_data: dict[str, Any],
    tool_name: str | None = None,
) -> tuple[TraceStep, float]:
    # Initial status uses valid Section 9 enum value ("failed") until step completes as "passed".
    step = TraceStep(
        trace_id=trace_id,
        step_number=step_number,
        step_type=step_type,
        agent_name=agent_name,
        tool_name=tool_name,
        input=input_data,
        output={},
        status="failed",
        error_message=None,
        latency_ms=0,
        prompt_tokens=0,
        completion_tokens=0,
        cost_usd=Decimal("0.000000"),
    )
    db.add(step)
    db.flush()
    return step, time.perf_counter()


def _finish_step(
    step: TraceStep,
    start_perf: float,
    *,
    status: str,
    output_data: dict[str, Any],
    error_message: str | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cost_usd: Decimal = Decimal("0.000000"),
) -> None:
    step.status = status
    step.output = output_data
    step.error_message = error_message[:1000] if error_message else None
    step.latency_ms = int((time.perf_counter() - start_perf) * 1000)
    step.prompt_tokens = prompt_tokens
    step.completion_tokens = completion_tokens
    step.cost_usd = cost_usd


def _draft_rank(draft: RAGDraftResult, verification: VerificationResult) -> tuple[int, int, int, float]:
    return (
        1 if verification.passed else 0,
        -len(verification.invalid_citations),
        -int(verification.missing_citations),
        verification.confidence,
    )


def run_verified_rag_pipeline(
    db: Session,
    *,
    query: str,
    chunks: list[Any],
    history: list[dict[str, str]],
    rag_agent: GeneralRAGAgent,
    verifier: VerificationAgent,
    max_retries: int,
    trace_id: UUID,
    starting_step_number: int = 1,
) -> Iterator[
    tuple[str, dict[str, Any]]
    | tuple[str, RAGDraftResult, VerificationResult, int, int, int, Decimal, int]
]:
    """Run RAG generation + verification retry loop, yielding Section 11 status payloads and final bundle."""
    total_prompt = 0
    total_completion = 0
    total_cost = Decimal("0.000000")
    retry_feedback: str | None = None
    step_num = starting_step_number

    best_draft: RAGDraftResult | None = None
    best_verification: VerificationResult | None = None
    best_rank: tuple[int, int, int, float] | None = None
    retries_used = 0

    max_attempts = max(0, max_retries) + 1
    for attempt in range(1, max_attempts + 1):
        yield (
            "event",
            sse_status(
                "generate",
                "drafting answer"
                if attempt == 1
                else f"redrafting answer (attempt {attempt}/{max_attempts})",
            ),
        )
        gen_step, gen_t0 = _create_step(
            db,
            trace_id=trace_id,
            step_number=step_num,
            step_type="generate",
            agent_name="rag_general",
            input_data={
                "attempt": attempt,
                "chunks_count": len(chunks),
                "has_retry_feedback": bool(retry_feedback),
            },
        )
        step_num += 1

        draft = rag_agent.generate_draft(
            query,
            chunks,
            history=history,
            retry_feedback=retry_feedback,
            db=db,
            trace_id=trace_id,
            trace_step_id=gen_step.id,
        )
        gen_in = draft.llm_result.prompt_tokens if draft.llm_result else 0
        gen_out = draft.llm_result.completion_tokens if draft.llm_result else 0
        gen_cost = draft.llm_result.cost_usd if draft.llm_result else Decimal("0.000000")
        total_prompt += gen_in
        total_completion += gen_out
        total_cost += gen_cost
        _finish_step(
            gen_step,
            gen_t0,
            status="passed",
            output_data={
                "chars": len(draft.answer),
                "citations_count": len(draft.citations),
                "invalid_citations": draft.invalid_citations,
                "is_abstention": draft.is_abstention,
            },
            prompt_tokens=gen_in,
            completion_tokens=gen_out,
            cost_usd=gen_cost,
        )

        yield ("event", sse_status("verify", f"checking claims and citations (attempt {attempt}/{max_attempts})"))
        ver_step, ver_t0 = _create_step(
            db,
            trace_id=trace_id,
            step_number=step_num,
            step_type="verify",
            agent_name="verification",
            input_data={"attempt": attempt, "citations_count": len(draft.citations)},
        )
        step_num += 1

        verification = verifier.verify(
            query,
            draft,
            chunks,
            db=db,
            trace_id=trace_id,
            trace_step_id=ver_step.id,
        )
        ver_in = verification.llm_result.prompt_tokens if verification.llm_result else 0
        ver_out = verification.llm_result.completion_tokens if verification.llm_result else 0
        ver_cost = verification.llm_result.cost_usd if verification.llm_result else Decimal("0.000000")
        total_prompt += ver_in
        total_completion += ver_out
        total_cost += ver_cost
        _finish_step(
            ver_step,
            ver_t0,
            status="passed" if verification.passed else "failed",
            output_data={
                "supported": verification.supported,
                "confidence": round(verification.confidence, 4),
                "unsupported_claims": verification.unsupported_claims,
                "invalid_citations": verification.invalid_citations,
                "missing_citations": verification.missing_citations,
            },
            error_message=None if verification.passed else verification.to_retry_feedback(),
            prompt_tokens=ver_in,
            completion_tokens=ver_out,
            cost_usd=ver_cost,
        )

        retries_used = attempt - 1
        rank = _draft_rank(draft, verification)
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best_draft = draft
            best_verification = verification

        if verification.passed:
            yield ("event", sse_status("verify", f"passed (confidence {verification.confidence:.2f})"))
            break

        if attempt < max_attempts:
            retry_feedback = verification.to_retry_feedback()
            retry_step, retry_t0 = _create_step(
                db,
                trace_id=trace_id,
                step_number=step_num,
                step_type="retry",
                agent_name="verification",
                input_data={"attempt": attempt, "max_retries": max_retries},
            )
            step_num += 1
            _finish_step(
                retry_step,
                retry_t0,
                status="passed",
                output_data={"feedback": retry_feedback[:500]},
            )
            yield ("event", sse_status("retry", f"verification failed — retrying ({attempt}/{max_retries})"))
        else:
            yield ("event", sse_status("verify", "max retries reached — returning best grounded draft"))

    assert best_draft is not None and best_verification is not None
    yield (
        "__result__",
        best_draft,
        best_verification,
        retries_used,
        total_prompt,
        total_completion,
        total_cost,
        step_num,
    )


def ensure_or_create_conversation(
    db: Session,
    *,
    user_id: UUID,
    conversation_id: UUID | None,
    message: str,
) -> tuple[Conversation, list[dict[str, str]]]:
    if conversation_id is not None:
        conv = get_owned_conversation(db, conversation_id, user_id)
        history = load_recent_history(db, conv.id, limit=6)
        return conv, history
    conv = Conversation(user_id=user_id, title=_make_title(message))
    db.add(conv)
    db.flush()
    db.commit()
    return conv, []


def stream_chat_query(
    *,
    settings: Settings,
    user_id: UUID,
    conversation_id: UUID,
    message: str,
    history: list[dict[str, str]],
    user_role: str = "employee",
    large_llm: LLMClient | None = None,
    small_llm: LLMClient | None = None,
    client_ip: str = "",
    bypass_rate_limit: bool = False,
) -> Iterator[str]:
    """End-to-end SSE generator backed by the Phase 4 custom LangGraph StateGraph."""
    from app.agents.graph import DEFAULT_RECURSION_LIMIT, run_atlas_graph
    from app.agents.state import MAX_TOOL_ITERATIONS, GraphDeps
    from app.services.retrieval import access_levels_for_role

    turn_start = time.perf_counter()
    db = SessionLocal()
    trace: Trace | None = None
    sse_queue: list[dict[str, Any]] = []
    deps: GraphDeps | None = None

    rag_client = large_llm or get_large_llm_client(settings)
    small_client = small_llm or get_small_llm_client(settings)
    max_retries = max(0, int(settings.MAX_VERIFICATION_RETRIES))
    query_text = message.strip()
    allowed_levels = list(access_levels_for_role(user_role))

    try:
        conversation = get_owned_conversation(db, conversation_id, user_id)

        trace = Trace(
            conversation_id=conversation.id,
            message_id=None,
            user_id=user_id,
            user_query_redacted=redact_for_logs(query_text),
            route="general",
            complexity="simple",
            model_tier_used=rag_client.model_tier.value,
            cache_hit=False,
            status="failed",
            failed_step_number=None,
            total_latency_ms=0,
            total_prompt_tokens=0,
            total_completion_tokens=0,
            total_cost_usd=Decimal("0.000000"),
        )
        db.add(trace)
        db.flush()

        user_msg = Message(
            conversation_id=conversation.id,
            role="user",
            content=query_text,
            citations=[],
            trace_id=trace.id,
            status="complete",
        )
        conversation.updated_at = _utc_now()
        db.add(user_msg)
        db.commit()

        deps = GraphDeps(
            db=db,
            settings=settings,
            trace_id=trace.id,
            user_id=user_id,
            user_role=user_role,
            large_llm=rag_client,
            small_llm=small_client,
            max_verification_retries=max_retries,
            max_tool_iterations=MAX_TOOL_ITERATIONS,
            emit_event=sse_queue.append,
            create_step=_create_step,
            finish_step=_finish_step,
        )

        yield format_sse(sse_status("route", "routing to specialist agent"))
        from app.core.rate_limit import bind_turn_quota
        with bind_turn_quota(settings, client_ip, bypass=bypass_rate_limit):
            final_state, interrupt_payload = run_atlas_graph(
                {
                    "query": query_text,
                    "user_id": str(user_id),
                    "user_role": user_role,
                    "allowed_access_levels": allowed_levels,
                    "conversation_id": str(conversation.id),
                    "trace_id": str(trace.id),
                    "history": list(history or []),
                    "total_prompt_tokens": 0,
                    "total_completion_tokens": 0,
                    "total_cost_usd": "0.000000",
                },
                deps,
                thread_id=str(conversation.id),
                recursion_limit=DEFAULT_RECURSION_LIMIT,
            )

        for queued_evt in sse_queue:
            yield format_sse(queued_evt)

        total_prompt = int(final_state.get("total_prompt_tokens", 0))
        total_completion = int(final_state.get("total_completion_tokens", 0))
        total_cost = Decimal(str(final_state.get("total_cost_usd", "0.000000")))
        is_blocked = bool(final_state.get("security_blocked"))
        route_used = "blocked" if is_blocked else str(final_state.get("route", "general"))
        complexity_used = str(final_state.get("complexity", "simple"))
        raw_tier = str(final_state.get("model_tier_used") or "")
        is_cache_hit = bool(final_state.get("cache_hit", False))
        if raw_tier in {"small", "large", "cache"}:
            tier_used = raw_tier
        elif is_blocked and total_prompt == 0 and total_completion == 0:
            tier_used = "small"
        else:
            tier_used = rag_client.model_tier.value

        citation_dicts: list[dict[str, Any]] = []
        if is_blocked:
            answer_text = str(final_state.get("final_answer", ""))
            trace_status = "blocked"
        elif interrupt_payload:
            from app.services.approvals import create_approval_request

            raw_irq = (
                interrupt_payload[0]
                if isinstance(interrupt_payload, (list, tuple)) and interrupt_payload
                else interrupt_payload
            )
            irq_val = getattr(raw_irq, "value", raw_irq)
            pending_dict = (
                dict(irq_val)
                if isinstance(irq_val, dict)
                else dict(final_state.get("pending_approval") or {})
            )
            action_type = str(pending_dict.get("action_type") or "create_ticket")
            summary = str(pending_dict.get("summary") or query_text).strip()[:255]
            category = str(pending_dict.get("category") or "other").strip().lower()
            priority = str(pending_dict.get("priority") or "medium").strip().lower()
            reason = str(
                pending_dict.get("reason")
                or "Human approval required before executing this action."
            )
            approval = create_approval_request(
                db,
                requested_by_user=user_id,
                action_type=action_type,
                action_payload={
                    "summary": summary,
                    "description": str(pending_dict.get("description") or query_text).strip(),
                    "category": category,
                    "priority": priority,
                },
                risk_level="high" if priority == "high" else "medium",
                reason=reason,
                trace_id=trace.id,
                conversation_id=conversation.id,
                commit=False,
            )
            answer_text = (
                "I have proposed an IT ticket and queued it for admin approval.\n\n"
                f"- **Approval ID:** `{approval.id}`\n"
                f"- **Summary:** {summary}\n"
                f"- **Category / Priority:** `{category}` / `{priority}`\n\n"
                "Open **`/approvals`** to approve (which creates an `ACME-xxxx` ticket) or reject this request."
            )
            trace_status = "needs_approval"
        else:
            answer_text = str(final_state.get("final_answer", ""))
            citation_dicts = list(final_state.get("final_citations") or [])
            trace_status = "success"

        resp_step, resp_t0 = _create_step(
            db,
            trace_id=trace.id,
            step_number=deps.next_step_num(),
            step_type="respond",
            agent_name=str(final_state.get("route_node", "general_agent")),
            input_data={"verification_passed": bool(final_state.get("verify_passed", False)), "route": route_used},
        )
        for piece in chunk_text_for_sse(answer_text):
            yield format_sse(sse_token(piece))
        yield format_sse(sse_citations(citation_dicts))

        _finish_step(
            resp_step,
            resp_t0,
            status="failed" if is_blocked else ("needs_approval" if interrupt_payload else "passed"),
            output_data={
                "chars": len(answer_text),
                "citations_count": len(citation_dicts),
                "tool_iterations": int(final_state.get("tool_iterations", 0)),
            },
        )

        latency_ms = int((time.perf_counter() - turn_start) * 1000)
        assistant_msg = Message(
            conversation_id=conversation.id,
            role="assistant",
            content=answer_text,
            citations=citation_dicts,
            trace_id=trace.id,
            status="blocked" if is_blocked else "complete",
        )
        db.add(assistant_msg)
        db.flush()

        conversation.updated_at = _utc_now()
        trace.message_id = assistant_msg.id
        trace.route = route_used
        trace.complexity = complexity_used
        trace.model_tier_used = tier_used
        trace.cache_hit = is_cache_hit
        trace.status = trace_status
        trace.failed_step_number = None
        trace.total_latency_ms = latency_ms
        trace.total_prompt_tokens = total_prompt
        trace.total_completion_tokens = total_completion
        trace.total_cost_usd = total_cost
        db.commit()
        db.refresh(assistant_msg)

        yield format_sse(
            sse_done(
                trace_id=trace.id,
                message_id=assistant_msg.id,
                model_tier=tier_used,
                cache_hit=is_cache_hit,
                cost_usd=total_cost,
                latency_ms=latency_ms,
                status=assistant_msg.status.value if hasattr(assistant_msg.status, "value") else str(assistant_msg.status),
            )
        )
    except AppError as exc:
        db.rollback()
        if trace is not None:
            try:
                failed = db.get(Trace, trace.id)
                if failed is not None:
                    failed.status = "failed"
                    failed.failed_step_number = deps.step_counter if deps else 1
                    failed.total_latency_ms = int((time.perf_counter() - turn_start) * 1000)
                    db.commit()
            except Exception:
                db.rollback()
        yield format_sse(sse_error(exc.message))
    except Exception:
        logger.exception("Unhandled error during chat SSE stream")
        db.rollback()
        if trace is not None:
            try:
                failed = db.get(Trace, trace.id)
                if failed is not None:
                    failed.status = "failed"
                    failed.failed_step_number = deps.step_counter if deps else 1
                    failed.total_latency_ms = int((time.perf_counter() - turn_start) * 1000)
                    db.commit()
            except Exception:
                db.rollback()
        yield format_sse(sse_error("Unexpected error generating answer."))
    finally:
        db.close()
