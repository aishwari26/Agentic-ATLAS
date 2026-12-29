from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.errors import AppError
from app.db.models import User, UserRole
from app.schemas.traces import TraceDetailResponse, TraceSummaryResponse
from app.services.tracing import get_trace_detail, list_traces

router = APIRouter(prefix="/traces", tags=["traces"])


def _require_admin_user(current_user: User) -> None:
    if current_user.role != UserRole.ADMIN:
        raise AppError(403, "FORBIDDEN", "Admin access required to view execution traces.")


@router.get("", response_model=list[TraceSummaryResponse])
def get_traces(
    limit: int = Query(default=50, ge=1, le=200),
    route: str | None = Query(default=None),
    status: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TraceSummaryResponse]:
    _require_admin_user(current_user)
    rows = list_traces(db, limit=limit, route=route, status=status)
    return [TraceSummaryResponse.model_validate(r) for r in rows]


@router.get("/{trace_id}", response_model=TraceDetailResponse)
def get_trace(
    trace_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TraceDetailResponse:
    _require_admin_user(current_user)
    detail = get_trace_detail(db, trace_id)
    return TraceDetailResponse.model_validate(detail)
