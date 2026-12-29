from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin
from app.config import get_settings
from app.db.models import User
from app.schemas.costs import CostsSummaryResponse
from app.services.costs import get_costs_summary

router = APIRouter(prefix="/costs", tags=["costs"])


@router.get("/summary", response_model=CostsSummaryResponse)
def read_costs_summary(
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> CostsSummaryResponse:
    return get_costs_summary(db, get_settings(), days=days)
