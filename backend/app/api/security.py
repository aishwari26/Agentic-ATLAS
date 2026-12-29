from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin
from app.db.models import User
from app.schemas.security import SecurityEventResponse
from app.services.security_events import list_security_events

router = APIRouter(prefix="/security", tags=["security"])


@router.get("/events", response_model=list[SecurityEventResponse])
def get_security_events(
    limit: int = Query(default=50, ge=1, le=200),
    event_type: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    route: str | None = Query(default=None),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[SecurityEventResponse]:
    rows = list_security_events(
        db,
        limit=limit,
        event_type=event_type,
        severity=severity,
        route=route,
    )
    return [SecurityEventResponse.model_validate(r) for r in rows]
