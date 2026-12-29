import logging
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin
from app.config import Settings, get_settings
from app.core.errors import AppError
from app.db.models import (
    Document,
    DocumentChunk,
    DocumentDepartment,
    InjectionEvent,
    PIIFinding,
    User,
)
from app.schemas.documents import (
    DocumentDeleteResponse,
    DocumentDetailResponse,
    DocumentListItem,
    DocumentUploadResponse,
    InjectionEventBrief,
    PIISummaryItem,
)
from app.services.ingestion import (
    MAX_UPLOAD_SIZE_BYTES,
    create_document_record,
    invalidate_department_cache,
    run_ingestion_background,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])


@router.post(
    "/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    title: str = Form(...),
    department: DocumentDepartment = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
) -> DocumentUploadResponse:
    content_bytes = await file.read(MAX_UPLOAD_SIZE_BYTES + 1)
    doc = create_document_record(
        db,
        filename=file.filename or "",
        title=title,
        department=department,
        content_bytes=content_bytes,
        uploaded_by=current_user.id,
    )
    background_tasks.add_task(run_ingestion_background, doc.id, content_bytes)
    logger.info(
        "Queued document ingestion",
        extra={
            "document_id": str(doc.id),
            "title": doc.title,
            "department": doc.department.value,
            "version": doc.version,
            "uploaded_by": str(current_user.id),
        },
    )
    return DocumentUploadResponse(id=doc.id, status=doc.status)


@router.get("", response_model=list[DocumentListItem])
def list_documents(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> list[DocumentListItem]:
    docs = list(db.scalars(select(Document).order_by(Document.created_at.desc())).all())
    if not docs:
        return []

    doc_ids = [doc.id for doc in docs]
    flagged_ids = set(
        db.scalars(
            select(InjectionEvent.document_id)
            .where(InjectionEvent.document_id.in_(doc_ids))
            .distinct()
        ).all()
    )

    return [
        DocumentListItem(
            id=doc.id,
            filename=doc.filename,
            title=doc.title,
            department=doc.department,
            version=doc.version,
            status=doc.status,
            page_count=doc.page_count,
            pii_found_count=doc.pii_found_count,
            injection_flag=doc.id in flagged_ids,
            created_at=doc.created_at,
            updated_at=doc.updated_at,
        )
        for doc in docs
    ]


@router.get("/{document_id}", response_model=DocumentDetailResponse)
def get_document(
    document_id: UUID,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> DocumentDetailResponse:
    doc = db.get(Document, document_id)
    if doc is None:
        raise AppError(404, "DOCUMENT_NOT_FOUND", "Document not found.")

    chunk_count = int(
        db.scalar(
            select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == doc.id)
        )
        or 0
    )
    active_chunk_count = int(
        db.scalar(
            select(func.count(DocumentChunk.id)).where(
                DocumentChunk.document_id == doc.id,
                func.coalesce(DocumentChunk.metadata_["active"].astext, "true") == "true",
            )
        )
        or 0
    )

    pii_rows = db.execute(
        select(PIIFinding.entity_type, func.count(PIIFinding.id))
        .where(PIIFinding.document_id == doc.id)
        .group_by(PIIFinding.entity_type)
        .order_by(PIIFinding.entity_type)
    ).all()
    pii_summary = [PIISummaryItem(entity_type=etype, count=int(cnt)) for etype, cnt in pii_rows]

    events = list(
        db.scalars(
            select(InjectionEvent)
            .where(InjectionEvent.document_id == doc.id)
            .order_by(InjectionEvent.created_at.desc())
        ).all()
    )

    return DocumentDetailResponse(
        id=doc.id,
        filename=doc.filename,
        title=doc.title,
        department=doc.department,
        version=doc.version,
        status=doc.status,
        page_count=doc.page_count,
        pii_found_count=doc.pii_found_count,
        injection_flag=bool(events),
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        content_hash=doc.content_hash,
        uploaded_by=doc.uploaded_by,
        chunk_count=chunk_count,
        active_chunk_count=active_chunk_count,
        pii_summary=pii_summary,
        injection_events=[
            InjectionEventBrief(
                id=ev.id,
                source=ev.source.value,
                detected_pattern=ev.detected_pattern,
                detector=ev.detector.value,
                severity=ev.severity.value,
                action_taken=ev.action_taken.value,
                snippet_redacted=ev.snippet_redacted,
                created_at=ev.created_at,
            )
            for ev in events
        ],
    )


@router.delete("/{document_id}", response_model=DocumentDeleteResponse)
def delete_document(
    document_id: UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _admin: User = Depends(require_admin),
) -> DocumentDeleteResponse:
    doc = db.get(Document, document_id)
    if doc is None:
        raise AppError(404, "DOCUMENT_NOT_FOUND", "Document not found.")

    department_value = doc.department.value
    db.delete(doc)
    invalidated = invalidate_department_cache(db, department_value, settings.REDIS_URL)
    db.commit()

    logger.info(
        "Deleted document",
        extra={
            "document_id": str(document_id),
            "department": department_value,
            "cache_entries_invalidated": invalidated,
        },
    )
    return DocumentDeleteResponse(
        id=document_id,
        deleted=True,
        cache_entries_invalidated=invalidated,
    )
