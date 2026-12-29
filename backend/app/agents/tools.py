import logging
import re

logger = logging.getLogger(__name__)
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Reimbursement, SystemServiceName, SystemStatus, Ticket
from app.services.llm import LLMClient, record_model_call
from app.services.retrieval import RetrievedChunk, retrieve_chunks

_CLAIM_ID_RE = re.compile(r"\b(CLM-[A-Z0-9-]+)\b", re.IGNORECASE)
_TICKET_ID_RE = re.compile(r"\b(ACME-\d+)\b", re.IGNORECASE)
_SYSTEM_STATUS_KEYWORDS = re.compile(
    r"\b(status|down|outage|degraded|working|issue|broken|up)\b", re.IGNORECASE
)


def chunk_to_dict(chunk: RetrievedChunk) -> dict[str, Any]:
    return {
        "chunk_id": str(chunk.chunk_id),
        "document_id": str(chunk.document_id),
        "document_title": chunk.document_title,
        "department": chunk.department,
        "version": chunk.version,
        "section_heading": chunk.section_heading,
        "page_number": chunk.page_number,
        "content": chunk.content,
        "snippet": chunk.snippet,
        "score": chunk.score,
        "vector_rank": chunk.vector_rank,
        "fts_rank": chunk.fts_rank,
        "rrf_score": chunk.rrf_score,
        "rerank_score": chunk.rerank_score,
        "access_level": chunk.access_level,
    }


def dict_to_chunk_obj(data: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(
        chunk_id=data.get("chunk_id"),
        document_id=data.get("document_id"),
        document_title=data.get("document_title", "Untitled Document"),
        department=data.get("department", "general"),
        version=data.get("version"),
        section_heading=data.get("section_heading", "General"),
        page_number=data.get("page_number"),
        content=data.get("content", ""),
        snippet=data.get("snippet", ""),
        score=data.get("score", 0.0),
    )


def search_documents_tool(
    db: Session,
    query: str,
    *,
    department: str | None,
    supervisor_confidence: float,
    allowed_access_levels: tuple[str, ...],
    include_all_versions: bool,
    settings: Settings,
    embedding_client: Any = None,
    trace_id: UUID | None = None,
    trace_step_id: UUID | None = None,
) -> dict[str, Any]:
    res = retrieve_chunks(
        db,
        query,
        department=department,
        supervisor_confidence=supervisor_confidence,
        allowed_access_levels=allowed_access_levels,
        include_all_versions=include_all_versions,
        settings=settings,
        embedding_client=embedding_client,
        trace_id=trace_id,
        trace_step_id=trace_step_id,
    )
    return {
        "found": bool(res.found),
        "confidence": float(res.confidence),
        "chunks": [chunk_to_dict(c) for c in res.chunks],
        "reranked": bool(res.reranked),
    }


def wants_system_status(query: str) -> bool:
    q = (query or "").lower()
    mentions_service = any(name in q for name in ("vpn", "wifi", "wi-fi", "sso", "email", "mail", "system"))
    return mentions_service and bool(_SYSTEM_STATUS_KEYWORDS.search(q))


def check_system_status_tool(db: Session, query: str) -> list[dict[str, Any]]:
    q = (query or "").lower()
    targets: list[SystemServiceName] = []
    if "vpn" in q:
        targets.append(SystemServiceName.VPN)
    if "email" in q or "mail" in q:
        targets.append(SystemServiceName.EMAIL)
    if "sso" in q:
        targets.append(SystemServiceName.SSO)
    if "wifi" in q or "wi-fi" in q:
        targets.append(SystemServiceName.WIFI)

    stmt = select(SystemStatus)
    if targets:
        stmt = stmt.where(SystemStatus.service_name.in_(targets))
    rows = list(db.scalars(stmt.order_by(SystemStatus.service_name.asc())).all())
    virtual_chunks: list[dict[str, Any]] = []
    for row in rows:
        svc = row.service_name.value.upper()
        status_text = row.status.value
        msg = row.message or "No active incident notes."
        content = (
            f"Service: {svc} | Current Status: {status_text} | Details: {msg} "
            f"| Updated: {row.updated_at.isoformat()}"
        )
        virtual_chunks.append(
            {
                "chunk_id": f"live-status-{row.service_name.value}",
                "document_id": "live-system-status",
                "document_title": "Live System Status",
                "department": "it",
                "version": 1,
                "section_heading": svc,
                "page_number": 1,
                "content": content,
                "snippet": content[:200],
                "score": 1.0,
                "access_level": "internal",
            }
        )
    return virtual_chunks


def wants_ticket_status(query: str) -> bool:
    q = (query or "").lower()
    return bool(_TICKET_ID_RE.search(q)) or ("my ticket" in q or "ticket status" in q)


def check_ticket_status_tool(
    db: Session,
    query: str,
    *,
    user_id: UUID,
    user_role: str,
) -> list[dict[str, Any]]:
    match = _TICKET_ID_RE.search(query or "")
    stmt = select(Ticket)
    if match:
        ticket_num = match.group(1).upper()
        stmt = stmt.where(Ticket.ticket_number == ticket_num)
        if user_role.lower() != "admin":
            stmt = stmt.where(Ticket.requester_id == user_id)
    else:
        stmt = stmt.where(Ticket.requester_id == user_id).order_by(Ticket.created_at.desc()).limit(5)

    rows = list(db.scalars(stmt).all())
    virtual_chunks: list[dict[str, Any]] = []
    for row in rows:
        content = (
            f"Ticket {row.ticket_number} | Status: {row.status.value} | Priority: {row.priority.value} "
            f"| Category: {row.category.value} | Summary: {row.summary}"
        )
        virtual_chunks.append(
            {
                "chunk_id": f"live-ticket-{row.ticket_number}",
                "document_id": "live-ticket-status",
                "document_title": "Live Ticket Status",
                "department": "it",
                "version": 1,
                "section_heading": row.ticket_number,
                "page_number": 1,
                "content": content,
                "snippet": content[:200],
                "score": 1.0,
                "access_level": "internal",
            }
        )
    return virtual_chunks


def wants_reimbursement_status(query: str) -> bool:
    q = (query or "").lower()
    return bool(_CLAIM_ID_RE.search(q)) or any(
        phrase in q for phrase in ("my claim", "claim status", "reimbursement status", "my reimbursement")
    )


def check_reimbursement_status_tool(
    db: Session,
    query: str,
    *,
    user_id: UUID,
    user_role: str,
) -> list[dict[str, Any]]:
    match = _CLAIM_ID_RE.search(query or "")
    stmt = select(Reimbursement)
    if match:
        cid = match.group(1).upper()
        stmt = stmt.where(Reimbursement.claim_id == cid)
        if user_role.lower() != "admin":
            stmt = stmt.where(Reimbursement.user_id == user_id)
    else:
        stmt = stmt.where(Reimbursement.user_id == user_id).order_by(Reimbursement.submitted_at.desc()).limit(5)

    rows = list(db.scalars(stmt).all())
    virtual_chunks: list[dict[str, Any]] = []
    for row in rows:
        pay_dt = row.expected_payment_date.isoformat() if row.expected_payment_date else "TBD"
        content = (
            f"Claim {row.claim_id} | Status: {row.status.value} | Amount: {row.amount} {row.currency} "
            f"| Submitted: {row.submitted_at.date().isoformat()} | Expected Payment: {pay_dt}"
        )
        virtual_chunks.append(
            {
                "chunk_id": f"live-claim-{row.claim_id}",
                "document_id": "live-claim-status",
                "document_title": "Live Claim Status",
                "department": "finance",
                "version": 1,
                "section_heading": row.claim_id,
                "page_number": 1,
                "content": content,
                "snippet": content[:200],
                "score": 1.0,
                "access_level": "internal",
            }
        )
    return virtual_chunks


def rewrite_query_with_llm(
    llm: LLMClient,
    original_query: str,
    current_query: str,
    *,
    iteration: int,
    prior_rewrites: list[str],
    db: Session | None = None,
    trace_id: UUID | None = None,
    trace_step_id: UUID | None = None,
) -> tuple[str, Any]:
    messages = [
        {
            "role": "system",
            "content": (
                "Rewrite the search query using concrete enterprise HR/IT/Finance policy keywords "
                "to improve document retrieval. Return ONLY the rewritten query text (no quotes)."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Original question: {original_query}\n"
                f"Previous weak query: {current_query}\n"
                f"Attempt: {iteration}\n"
                f"Already tried: {', '.join(prior_rewrites) or 'none'}"
            ),
        },
    ]
    try:
        res = llm.complete(messages, temperature=0.2, max_tokens=80)
        if db is not None:
            record_model_call(db, res, trace_id=trace_id, trace_step_id=trace_step_id)
        cleaned = (res.content or "").strip().strip('"').strip("'")
        if not cleaned:
            cleaned = f"{original_query} policy guidelines"
        return cleaned, res
    except Exception as exc:
        logger.warning("Query rewrite skipped due to LLM error: %s", exc)
        return f"{original_query} policy guidelines", None
