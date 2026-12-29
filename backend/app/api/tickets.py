from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_roles
from app.db.models import Ticket, User, UserRole
from app.schemas.approvals import ApprovalResponse
from app.schemas.tickets import TicketProposeRequest, TicketResponse
from app.services.approvals import create_approval_request, serialize_approvals
from app.services.ticketing import list_tickets, serialize_tickets

router = APIRouter(prefix="/tickets", tags=["tickets"])

from typing import Any as _MineAny
from fastapi import Depends as _MineDepends
from pydantic import BaseModel as _MineBaseModel
from sqlalchemy import select as _mine_select
from sqlalchemy.orm import Session as _MineSession
from app.api.deps import get_current_user as _mine_get_current_user, get_db as _mine_get_db
from app.db.models import Ticket as _MineTicket, User as _MineUser


class MyTicketItem(_MineBaseModel):
    id: str
    ticket_number: str
    summary: str
    description: str
    category: str
    priority: str
    status: str
    approval_id: str | None = None
    created_at: str | None = None


class MyTicketListResponse(_MineBaseModel):
    items: list[MyTicketItem]


@router.get("/mine", response_model=MyTicketListResponse)
def list_my_tickets(
    db: _MineSession = _MineDepends(_mine_get_db),
    current_user: _MineUser = _MineDepends(_mine_get_current_user),
) -> MyTicketListResponse:
    """Return only IT tickets requested by the authenticated user."""
    order_col = getattr(_MineTicket, "created_at", _MineTicket.id)
    rows = db.scalars(
        _mine_select(_MineTicket)
        .where(_MineTicket.requester_id == current_user.id)
        .order_by(order_col.desc())
    ).all()

    def _val(v: _MineAny) -> str:
        return v.value if hasattr(v, "value") else str(v)

    def _iso(v: _MineAny) -> str | None:
        return v.isoformat() if v is not None and hasattr(v, "isoformat") else None

    items = [
        MyTicketItem(
            id=str(row.id),
            ticket_number=str(row.ticket_number),
            summary=str(row.summary),
            description=str(getattr(row, "description", "") or ""),
            category=_val(row.category),
            priority=_val(row.priority),
            status=_val(row.status),
            approval_id=str(row.approval_id) if getattr(row, "approval_id", None) else None,
            created_at=_iso(getattr(row, "created_at", None)),
        )
        for row in rows
    ]
    return MyTicketListResponse(items=items)



@router.get("", response_model=list[TicketResponse])
def get_tickets(
    limit: int = Query(default=100, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TicketResponse]:
    owner_filter = None if current_user.role == UserRole.ADMIN else current_user.id
    rows = list_tickets(db, requester_id=owner_filter, limit=limit)
    return [TicketResponse(**item) for item in serialize_tickets(db, rows)]


@router.get("/by-number/{ticket_number}", response_model=TicketResponse)
def get_ticket_by_number(
    ticket_number: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    row = db.scalar(select(Ticket).where(Ticket.ticket_number == ticket_number.strip().upper()))
    if row is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    if current_user.role != UserRole.ADMIN and row.requester_id != current_user.id:
        raise HTTPException(status_code=403, detail="Insufficient permissions for this ticket.")
    return TicketResponse(**serialize_tickets(db, [row])[0])


@router.get("/{ticket_id}", response_model=TicketResponse)
def get_ticket_detail(
    ticket_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketResponse:
    row = db.get(Ticket, ticket_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    if current_user.role != UserRole.ADMIN and row.requester_id != current_user.id:
        raise HTTPException(status_code=403, detail="Insufficient permissions for this ticket.")
    return TicketResponse(**serialize_tickets(db, [row])[0])


@router.post("/propose", response_model=ApprovalResponse, status_code=status.HTTP_201_CREATED)
def propose_ticket(
    body: TicketProposeRequest,
    admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> ApprovalResponse:
    approval = create_approval_request(
        db,
        requested_by_user=admin_user.id,
        action_type="create_ticket",
        action_payload={
            "summary": body.summary.strip(),
            "description": body.description.strip(),
            "category": body.category.strip().lower(),
            "priority": body.priority.strip().lower(),
        },
        risk_level="medium" if body.priority.strip().lower() != "high" else "high",
        reason=body.reason.strip(),
    )
    return ApprovalResponse(**serialize_approvals(db, [approval])[0])
