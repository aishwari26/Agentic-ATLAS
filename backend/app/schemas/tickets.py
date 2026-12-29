from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class TicketResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    ticket_number: str
    requester_id: UUID
    requester_email: str | None = None
    summary: str
    description: str
    category: str
    priority: str
    status: str
    approval_id: UUID
    created_at: datetime


class TicketProposeRequest(BaseModel):
    summary: str = Field(..., min_length=4, max_length=255)
    description: str = Field(..., min_length=4, max_length=2000)
    category: str = Field(default="other")
    priority: str = Field(default="medium")
    reason: str = Field(
        default="IT ticket proposed via ATLAS HITL approval workflow.",
        max_length=1000,
    )
