from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ApprovalCreateRequest(BaseModel):
    action_type: str = Field(default="create_ticket")
    action_payload: dict[str, Any] = Field(default_factory=dict)
    risk_level: str = Field(default="medium")
    reason: str = Field(..., min_length=3, max_length=1000)
    trace_id: UUID | None = None
    conversation_id: UUID | None = None


class ApprovalDecisionRequest(BaseModel):
    review_note: str | None = Field(default=None, max_length=1000)


class ApprovalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    trace_id: UUID | None = None
    conversation_id: UUID | None = None
    requested_by_user: UUID
    requested_by_email: str | None = None
    action_type: str
    action_payload: dict[str, Any]
    risk_level: str
    reason: str
    status: str
    reviewed_by: UUID | None = None
    reviewed_by_email: str | None = None
    review_note: str | None = None
    result: dict[str, Any] | None = None
    created_at: datetime
    reviewed_at: datetime | None = None
    executed_at: datetime | None = None
