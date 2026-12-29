from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    InjectionAction,
    InjectionDetector,
    InjectionEvent,
    InjectionSeverity,
    InjectionSource,
    PIIFinding,
    PIISourceType,
    SecurityEvent,
)
from app.services.injection import InjectionCheckResult
from app.services.pii import PIIMatch, redact_for_logs

logger = logging.getLogger(__name__)


def _safe_uuid(val: Any) -> UUID | None:
    if val is None:
        return None
    if isinstance(val, UUID):
        return val
    try:
        return UUID(str(val))
    except Exception:
        return None


def log_security_event(
    db: Session | None,
    *,
    event_type: str,
    severity: str,
    route: str | None = None,
    rule_id: str | None = None,
    detector: str | None = None,
    action_taken: str = "blocked",
    detail: str = "",
    trace_id: UUID | None = None,
) -> dict[str, Any]:
    """Persist a PII-scrubbed security event (or return payload dict when db is None)."""
    clean_type = event_type if event_type in ("pii", "injection", "rbac", "policy") else "policy"
    clean_sev = severity if severity in ("low", "medium", "high") else "medium"
    clean_detail = redact_for_logs(detail or "")[:500]
    payload = {
        "event_type": clean_type,
        "severity": clean_sev,
        "route": (route or None),
        "rule_id": (rule_id or None),
        "detector": (detector or None),
        "action_taken": action_taken[:32],
        "detail": clean_detail,
        "trace_id": str(trace_id) if trace_id else None,
    }
    if db is not None:
        row = SecurityEvent(
            trace_id=_safe_uuid(trace_id),
            event_type=clean_type,
            severity=clean_sev,
            route=payload["route"],
            rule_id=payload["rule_id"],
            detector=payload["detector"],
            action_taken=payload["action_taken"],
            detail=clean_detail,
        )
        db.add(row)
        db.flush()
    logger.info(
        "security_event recorded type=%s severity=%s rule=%s action=%s",
        clean_type,
        clean_sev,
        rule_id or "",
        action_taken,
    )
    return payload


def log_pii_findings(
    db: Session | None,
    matches: list[PIIMatch],
    *,
    source_type: str,
    source_id: UUID | None = None,
    document_id: Any = None,
) -> None:
    if db is None or not matches:
        return
    src_enum = PIISourceType.CHUNK if source_type == "chunk" else (
        PIISourceType.DOCUMENT if source_type == "document" else PIISourceType.QUERY
    )
    doc_uuid = _safe_uuid(document_id)
    for m in matches:
        db.add(
            PIIFinding(
                source_type=src_enum,
                source_id=_safe_uuid(source_id),
                document_id=doc_uuid,
                entity_type=m.entity_type[:64],
                original_text_hash=m.original_hash,
                redacted_token=m.token[:64],
                start_offset=m.start,
                end_offset=m.end,
            )
        )
    db.flush()


def log_injection_record(
    db: Session | None,
    result: InjectionCheckResult,
    *,
    trace_id: UUID | None = None,
    document_id: Any = None,
) -> None:
    if db is None or not result.rule_id:
        return
    src_enum = (
        InjectionSource.RETRIEVED_DOCUMENT
        if result.source == "retrieved_document"
        else InjectionSource.USER_INPUT
    )
    det_enum = (
        InjectionDetector.LLM_JUDGE
        if result.detector == "llm_judge"
        else InjectionDetector.RULE
    )
    sev_enum = {
        "low": InjectionSeverity.LOW,
        "medium": InjectionSeverity.MEDIUM,
        "high": InjectionSeverity.HIGH,
    }.get(result.severity or "high", InjectionSeverity.HIGH)
    action_enum = InjectionAction.BLOCKED if result.blocked else InjectionAction.FLAGGED
    db.add(
        InjectionEvent(
            trace_id=_safe_uuid(trace_id),
            document_id=_safe_uuid(document_id),
            source=src_enum,
            detected_pattern=(result.detected_pattern or result.rule_id)[:255],
            detector=det_enum,
            severity=sev_enum,
            action_taken=action_enum,
            snippet_redacted=result.snippet_redacted[:500],
        )
    )
    db.flush()


def list_security_events(
    db: Session,
    *,
    limit: int = 50,
    event_type: str | None = None,
    severity: str | None = None,
    route: str | None = None,
) -> list[SecurityEvent]:
    stmt = select(SecurityEvent)
    if event_type:
        stmt = stmt.where(SecurityEvent.event_type == event_type.strip().lower())
    if severity:
        stmt = stmt.where(SecurityEvent.severity == severity.strip().lower())
    if route:
        stmt = stmt.where(SecurityEvent.route == route.strip().lower())
    stmt = stmt.order_by(SecurityEvent.timestamp.desc()).limit(limit)
    return list(db.execute(stmt).scalars().all())
