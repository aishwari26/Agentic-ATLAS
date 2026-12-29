from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_roles
from app.db.models import User, UserRole
from app.schemas.approvals import (
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    ApprovalResponse,
)
from app.services.approvals import (
    ApprovalStateError,
    approve_and_execute,
    create_approval_request,
    get_approval,
    list_approvals,
    reject_approval,
    serialize_approvals,
)

router = APIRouter(prefix="/approvals", tags=["approvals"])

from typing import Any as _MineAny
from fastapi import Depends as _MineDepends
from pydantic import BaseModel as _MineBaseModel
from sqlalchemy import select as _mine_select
from sqlalchemy.orm import Session as _MineSession
from app.api.deps import get_current_user as _mine_get_current_user, get_db as _mine_get_db
from app.db.models import Approval as _MineApproval, User as _MineUser


class MyApprovalItem(_MineBaseModel):
    id: str
    action_type: str
    risk_level: str
    reason: str | None = None
    status: str
    summary: str
    description: str
    category: str
    priority: str
    review_note: str | None = None
    result: dict[str, _MineAny] | None = None
    ticket_number: str | None = None
    created_at: str | None = None
    reviewed_at: str | None = None
    executed_at: str | None = None


class MyApprovalListResponse(_MineBaseModel):
    items: list[MyApprovalItem]


@router.get("/mine", response_model=MyApprovalListResponse)
def list_my_approvals(
    db: _MineSession = _MineDepends(_mine_get_db),
    current_user: _MineUser = _MineDepends(_mine_get_current_user),
) -> MyApprovalListResponse:
    """Return only approval requests submitted by the authenticated user."""
    order_col = getattr(_MineApproval, "created_at", _MineApproval.id)
    rows = db.scalars(
        _mine_select(_MineApproval)
        .where(_MineApproval.requested_by_user == current_user.id)
        .order_by(order_col.desc())
    ).all()

    def _val(v: _MineAny) -> str:
        return v.value if hasattr(v, "value") else str(v)

    def _iso(v: _MineAny) -> str | None:
        return v.isoformat() if v is not None and hasattr(v, "isoformat") else None

    items: list[MyApprovalItem] = []
    for row in rows:
        payload = dict(row.action_payload or {})
        res = dict(row.result) if isinstance(row.result, dict) else None
        t_num = str(res["ticket_number"]) if res and res.get("ticket_number") else None
        items.append(
            MyApprovalItem(
                id=str(row.id),
                action_type=_val(row.action_type),
                risk_level=_val(row.risk_level),
                reason=row.reason,
                status=_val(row.status),
                summary=str(payload.get("summary") or row.reason or "Action request"),
                description=str(payload.get("description") or ""),
                category=str(payload.get("category") or "other"),
                priority=str(payload.get("priority") or "medium"),
                review_note=getattr(row, "review_note", None),
                result=res,
                ticket_number=t_num,
                created_at=_iso(getattr(row, "created_at", None)),
                reviewed_at=_iso(getattr(row, "reviewed_at", None)),
                executed_at=_iso(getattr(row, "executed_at", None)),
            )
        )
    return MyApprovalListResponse(items=items)



@router.get("", response_model=list[ApprovalResponse])
def get_approvals(
    approval_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ApprovalResponse]:
    owner_filter = None if current_user.role == UserRole.ADMIN else current_user.id
    try:
        rows = list_approvals(db, status=approval_status, requested_by_user=owner_filter, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid status filter: {exc}") from exc
    return [ApprovalResponse(**item) for item in serialize_approvals(db, rows)]


@router.get("/{approval_id}", response_model=ApprovalResponse)
def get_approval_detail(
    approval_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApprovalResponse:
    row = get_approval(db, approval_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Approval request not found.")
    if current_user.role != UserRole.ADMIN and row.requested_by_user != current_user.id:
        raise HTTPException(status_code=403, detail="Insufficient permissions for this approval.")
    return ApprovalResponse(**serialize_approvals(db, [row])[0])


@router.post("", response_model=ApprovalResponse, status_code=status.HTTP_201_CREATED)
def create_approval(
    body: ApprovalCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApprovalResponse:
    action_type = body.action_type.strip().lower()
    # Aligned with POL-02: only admins may propose IT tickets.
    if action_type == "create_ticket" and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=403,
            detail="POL-02: Only admins may propose or create IT tickets.",
        )
    try:
        row = create_approval_request(
            db,
            requested_by_user=current_user.id,
            action_type=action_type,
            action_payload=body.action_payload,
            risk_level=body.risk_level,
            reason=body.reason,
            trace_id=body.trace_id,
            conversation_id=body.conversation_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid approval payload: {exc}") from exc
    return ApprovalResponse(**serialize_approvals(db, [row])[0])


@router.post("/{approval_id}/approve", response_model=ApprovalResponse)
def approve_request(
    approval_id: UUID,
    body: ApprovalDecisionRequest | None = None,
    admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> ApprovalResponse:
    try:
        row = approve_and_execute(
            db,
            approval_id=approval_id,
            admin_user=admin_user,
            review_note=body.review_note if body else None,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ApprovalStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ApprovalResponse(**serialize_approvals(db, [row])[0])


@router.post("/{approval_id}/reject", response_model=ApprovalResponse)
def reject_request(
    approval_id: UUID,
    body: ApprovalDecisionRequest | None = None,
    admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> ApprovalResponse:
    try:
        row = reject_approval(
            db,
            approval_id=approval_id,
            admin_user=admin_user,
            review_note=body.review_note if body else None,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ApprovalStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ApprovalResponse(**serialize_approvals(db, [row])[0])
