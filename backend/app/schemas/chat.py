from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field

FeedbackValue = Literal["up", "down"]


class ChatQueryRequest(BaseModel):
    """Section 21: POST /chat/query body {conversation_id?: uuid, message: string}."""

    conversation_id: UUID | None = None
    message: str = Field(..., min_length=1, max_length=4000)


class CitationItem(BaseModel):
    """Section 11 citation format."""

    title: str
    section: str
    page: int | None = None
    chunk_id: str | None = None


class ConversationSummary(BaseModel):
    """Section 21: GET /chat/conversations item {id, title, updated_at}."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    updated_at: datetime


class MessageResponse(BaseModel):
    """Section 21: messages with citations, status, trace_id, approval info, ticket number."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    role: str
    content: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    trace_id: UUID | None = None
    status: str
    feedback: FeedbackValue | None = None
    feedback_comment: str | None = None
    approval: dict[str, Any] | None = None
    ticket_number: str | None = None
    created_at: datetime
    cache_hit: bool = False

    @computed_field
    @property
    def cacheHit(self) -> bool:
        return self.cache_hit


class ConversationDetailResponse(ConversationSummary):
    messages: list[MessageResponse] = Field(default_factory=list)


class FeedbackRequest(BaseModel):
    """Section 21: POST /chat/feedback body {message_id, feedback: 'up'|'down', comment?}."""

    message_id: UUID
    feedback: FeedbackValue
    comment: str | None = Field(default=None, max_length=1000)


class FeedbackResponse(BaseModel):
    message_id: UUID
    feedback: FeedbackValue
    comment: str | None = None
