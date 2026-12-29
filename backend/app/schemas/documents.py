from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.db.models import DocumentDepartment, DocumentStatus


class DocumentUploadResponse(BaseModel):
    id: UUID
    status: DocumentStatus


class DocumentListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    title: str
    department: DocumentDepartment
    version: int
    status: DocumentStatus
    page_count: int
    pii_found_count: int
    injection_flag: bool
    created_at: datetime
    updated_at: datetime


class PIISummaryItem(BaseModel):
    entity_type: str
    count: int


class InjectionEventBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source: str
    detected_pattern: str
    detector: str
    severity: str
    action_taken: str
    snippet_redacted: str
    created_at: datetime


class DocumentDetailResponse(DocumentListItem):
    content_hash: str
    uploaded_by: UUID
    chunk_count: int
    active_chunk_count: int
    pii_summary: list[PIISummaryItem]
    injection_events: list[InjectionEventBrief]


class DocumentDeleteResponse(BaseModel):
    id: UUID
    deleted: bool
    cache_entries_invalidated: int
