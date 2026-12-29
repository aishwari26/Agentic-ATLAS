from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Approval,
    ApprovalActionType,
    ApprovalStatus,
    RiskLevel,
    User,
)
from app.services.ticketing import create_ticket_from_approval


class ApprovalStateError(ValueError):
    """Raised when attempting an invalid transition on an Approval record."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def coerce_action_type(value: str | None) -> ApprovalActionType:
    raw = (value or "create_ticket").strip().lower()
    return ApprovalActionType(raw)


def coerce_risk_level(value: str | None) -> RiskLevel:
    raw = (value or "medium").strip().lower()
    try:
        return RiskLevel(raw)
    except ValueError:
        return RiskLevel.MEDIUM


def create_approval_request(
    db: Session,
    *,
    requested_by_user: UUID,
    action_type: str = "create_ticket",
    action_payload: dict[str, Any] | None = None,
    risk_level: str = "medium",
    reason: str = "Human approval required before execution.",
    trace_id: UUID | None = None,
    conversation_id: UUID | None = None,
    commit: bool = True,
) -> Approval:
    row = Approval(
        trace_id=trace_id,
        conversation_id=conversation_id,
        requested_by_user=requested_by_user,
        action_type=coerce_action_type(action_type),
        action_payload=dict(action_payload or {}),
        risk_level=coerce_risk_level(risk_level),
        reason=(reason or "Human approval required.").strip(),
        status=ApprovalStatus.PENDING,
    )
    db.add(row)
    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return row


def list_approvals(
    db: Session,
    *,
    status: str | None = None,
    requested_by_user: UUID | None = None,
    limit: int = 100,
) -> list[Approval]:
    stmt = select(Approval).order_by(Approval.created_at.desc()).limit(limit)
    if status:
        stmt = stmt.where(Approval.status == ApprovalStatus(status.strip().lower()))
    if requested_by_user is not None:
        stmt = stmt.where(Approval.requested_by_user == requested_by_user)
    return list(db.scalars(stmt).all())


def get_approval(db: Session, approval_id: UUID) -> Approval | None:
    return db.get(Approval, approval_id)


def approve_and_execute(
    db: Session,
    *,
    approval_id: UUID,
    admin_user: User,
    review_note: str | None = None,
) -> Approval:
    row = db.scalar(
        select(Approval).where(Approval.id == approval_id).with_for_update()
    )
    if row is None:
        raise LookupError("Approval request not found.")
    if row.status != ApprovalStatus.PENDING:
        raise ApprovalStateError(f"Approval is already {row.status.value} and cannot be approved.")

    now = _utc_now()
    row.status = ApprovalStatus.APPROVED
    row.reviewed_by = admin_user.id
    row.review_note = review_note.strip() if review_note else None
    row.reviewed_at = now

    if row.action_type == ApprovalActionType.CREATE_TICKET:
        ticket = create_ticket_from_approval(
            db,
            approval_id=row.id,
            requester_id=row.requested_by_user,
            payload=dict(row.action_payload or {}),
        )
        row.status = ApprovalStatus.EXECUTED
        row.executed_at = _utc_now()
        row.result = {
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
            "status": ticket.status.value,
            "category": ticket.category.value,
            "priority": ticket.priority.value,
        }
    else:
        row.result = {
            "approved": True,
            "executed": False,
            "note": f"Approved action_type={row.action_type.value}; no automated executor configured.",
        }

    db.commit()
    db.refresh(row)
    return row


def reject_approval(
    db: Session,
    *,
    approval_id: UUID,
    admin_user: User,
    review_note: str | None = None,
) -> Approval:
    row = db.scalar(
        select(Approval).where(Approval.id == approval_id).with_for_update()
    )
    if row is None:
        raise LookupError("Approval request not found.")
    if row.status != ApprovalStatus.PENDING:
        raise ApprovalStateError(f"Approval is already {row.status.value} and cannot be rejected.")

    row.status = ApprovalStatus.REJECTED
    row.reviewed_by = admin_user.id
    row.review_note = review_note.strip() if review_note else None
    row.reviewed_at = _utc_now()
    row.result = {"rejected": True}
    db.commit()
    db.refresh(row)
    return row


def serialize_approvals(db: Session, rows: list[Approval]) -> list[dict[str, Any]]:
    user_ids: set[UUID] = set()
    for r in rows:
        user_ids.add(r.requested_by_user)
        if r.reviewed_by:
            user_ids.add(r.reviewed_by)
    email_map: dict[UUID, str] = {}
    if user_ids:
        for uid, email in db.execute(select(User.id, User.email).where(User.id.in_(user_ids))).all():
            email_map[uid] = email
    return [
        {
            "id": r.id,
            "trace_id": r.trace_id,
            "conversation_id": r.conversation_id,
            "requested_by_user": r.requested_by_user,
            "requested_by_email": email_map.get(r.requested_by_user),
            "action_type": r.action_type.value if hasattr(r.action_type, "value") else str(r.action_type),
            "action_payload": dict(r.action_payload or {}),
            "risk_level": r.risk_level.value if hasattr(r.risk_level, "value") else str(r.risk_level),
            "reason": r.reason,
            "status": r.status.value if hasattr(r.status, "value") else str(r.status),
            "reviewed_by": r.reviewed_by,
            "reviewed_by_email": email_map.get(r.reviewed_by) if r.reviewed_by else None,
            "review_note": r.review_note,
            "result": dict(r.result) if r.result is not None else None,
            "created_at": r.created_at,
            "reviewed_at": r.reviewed_at,
            "executed_at": r.executed_at,
        }
        for r in rows
    ]
