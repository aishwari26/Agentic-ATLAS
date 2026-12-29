import hashlib
import logging
import math
import re
from io import BytesIO
from pathlib import Path
from uuid import UUID

import redis
from docx import Document as DocxDocument
from pypdf import PdfReader
from sqlalchemy import cast, delete, func, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.errors import AppError
from app.db.models import (
    CacheEntry,
    Document,
    DocumentChunk,
    DocumentDepartment,
    DocumentStatus,
)
from app.db.session import SessionLocal
from app.services.chunking import ParsedSection, chunk_sections
from app.services.embeddings import EmbeddingClient, record_embedding_call

logger = logging.getLogger(__name__)

MAX_UPLOAD_SIZE_BYTES = 20 * 1024 * 1024  # 20 MB (Section 14)
ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".docx", ".txt", ".md"})
VALID_ACCESS_LEVELS: frozenset[str] = frozenset({"internal", "restricted"})


def normalize_access_level(value: str | None) -> str:
    level = (value or "internal").strip().lower()
    return level if level in VALID_ACCESS_LEVELS else "internal"

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_NUMBERED_HEADING_RE = re.compile(r"^(?:Section\s+)?(\d+(?:\.\d+)*)\.?[\s\-:]+([A-Z][^\n]{1,120})$")


def validate_upload_file(filename: str, content_bytes: bytes) -> str:
    safe_name = Path(filename or "").name.strip()
    if not safe_name:
        raise AppError(422, "INVALID_FILENAME", "Uploaded file must have a valid filename.")

    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise AppError(
            422,
            "UNSUPPORTED_FILE_TYPE",
            f"Unsupported file type '{ext}'. Allowed types: {allowed}.",
        )

    if not content_bytes:
        raise AppError(422, "EMPTY_FILE", "Uploaded file is empty.")

    if len(content_bytes) > MAX_UPLOAD_SIZE_BYTES:
        raise AppError(422, "FILE_TOO_LARGE", "Uploaded file exceeds the 20 MB limit.")

    return safe_name


def compute_content_hash(content_bytes: bytes) -> str:
    return hashlib.sha256(content_bytes).hexdigest()


def _detect_heading(line: str) -> str | None:
    stripped = line.strip()
    if not stripped:
        return None
    md_match = _MD_HEADING_RE.match(stripped)
    if md_match:
        return md_match.group(2).strip()
    if len(stripped) <= 130:
        num_match = _NUMBERED_HEADING_RE.match(stripped)
        if num_match:
            return f"{num_match.group(1)} {num_match.group(2).strip()}"
    return None


def _parse_text_lines(text: str, page_number: int | None = 1) -> list[ParsedSection]:
    sections: list[ParsedSection] = []
    current_heading = "General"
    current_page = page_number
    buffer: list[str] = []

    def _flush() -> None:
        joined = "\n".join(buffer).strip()
        if joined:
            sections.append(
                ParsedSection(
                    section_heading=current_heading,
                    page_number=current_page,
                    text=joined,
                )
            )
        buffer.clear()

    for raw_line in text.replace("\r\n", "\n").splitlines():
        if "\f" in raw_line:
            parts = raw_line.split("\f")
            for idx, part in enumerate(parts):
                heading = _detect_heading(part)
                if heading:
                    _flush()
                    current_heading = heading
                else:
                    buffer.append(part)
                if idx < len(parts) - 1:
                    _flush()
                    current_page = (current_page or 1) + 1
            continue

        heading = _detect_heading(raw_line)
        if heading:
            _flush()
            current_heading = heading
            continue
        buffer.append(raw_line)

    _flush()
    return sections


def _parse_pdf(content_bytes: bytes) -> tuple[list[ParsedSection], int]:
    reader = PdfReader(BytesIO(content_bytes))
    page_count = len(reader.pages)
    sections: list[ParsedSection] = []
    last_heading = "General"

    for page_idx, page in enumerate(reader.pages, start=1):
        extracted = page.extract_text() or ""
        page_sections = _parse_text_lines(extracted, page_number=page_idx)
        for sec in page_sections:
            heading = sec.section_heading if sec.section_heading != "General" else last_heading
            last_heading = heading
            sections.append(
                ParsedSection(
                    section_heading=heading,
                    page_number=page_idx,
                    text=sec.text,
                )
            )
    return sections, max(1, page_count)


def _parse_docx(content_bytes: bytes) -> tuple[list[ParsedSection], int]:
    doc = DocxDocument(BytesIO(content_bytes))
    sections: list[ParsedSection] = []
    current_heading = "General"
    buffer: list[str] = []
    total_words = 0

    def _flush() -> None:
        joined = "\n".join(buffer).strip()
        if joined:
            sections.append(
                ParsedSection(
                    section_heading=current_heading,
                    page_number=1,
                    text=joined,
                )
            )
        buffer.clear()

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        total_words += len(text.split())
        style_name = (para.style.name or "").lower() if para.style else ""
        detected = text if style_name.startswith("heading") else _detect_heading(text)
        if detected:
            _flush()
            current_heading = detected
            continue
        buffer.append(text)

    for table in doc.tables:
        for row in table.rows:
            row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            if row_text:
                total_words += len(row_text.split())
                buffer.append(row_text)

    _flush()
    estimated_pages = max(1, math.ceil(total_words / 350)) if total_words else 1
    return sections, estimated_pages


def extract_document_sections(filename: str, content_bytes: bytes) -> tuple[list[ParsedSection], int]:
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return _parse_pdf(content_bytes)
    if ext == ".docx":
        return _parse_docx(content_bytes)
    if ext in {".txt", ".md"}:
        decoded = content_bytes.decode("utf-8", errors="replace")
        sections = _parse_text_lines(decoded, page_number=1)
        page_count = max(1, decoded.count("\f") + 1)
        return sections, page_count
    raise AppError(422, "UNSUPPORTED_FILE_TYPE", f"Unsupported file extension: {ext}")


def invalidate_department_cache(db: Session, department: str, redis_url: str) -> int:
    """Invalidates cached answers for a department (or all departments for 'general')."""
    if department == DocumentDepartment.GENERAL.value:
        stmt = delete(CacheEntry)
        pattern = "atlas:cache:*"
    else:
        stmt = delete(CacheEntry).where(CacheEntry.department == department)
        pattern = f"atlas:cache:{department}:*"

    result = db.execute(stmt)
    deleted_count = int(result.rowcount or 0)

    try:
        client = redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            keys = list(client.scan_iter(match=pattern))
            if keys:
                client.delete(*keys)
        finally:
            client.close()
    except Exception as exc:
        logger.warning(
            "Redis cache invalidation skipped",
            extra={"department": department, "error": str(exc)},
        )

    return deleted_count


def create_document_record(
    db: Session,
    *,
    filename: str,
    title: str,
    department: DocumentDepartment,
    content_bytes: bytes,
    uploaded_by: UUID,
    access_level: str = "internal",
) -> Document:
    clean_title = title.strip()
    if not clean_title:
        raise AppError(422, "INVALID_TITLE", "Document title must not be empty.")

    safe_filename = validate_upload_file(filename, content_bytes)
    content_hash = compute_content_hash(content_bytes)

    max_version = db.scalar(
        select(func.max(Document.version)).where(
            func.lower(Document.title) == clean_title.lower(),
            Document.department == department,
        )
    )
    next_version = int(max_version or 0) + 1

    doc = Document(
        filename=safe_filename,
        title=clean_title,
        department=department,
        access_level=normalize_access_level(access_level),
        version=next_version,
        status=DocumentStatus.PROCESSING,
        content_hash=content_hash,
        page_count=0,
        pii_found_count=0,
        uploaded_by=uploaded_by,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def _deactivate_previous_versions(db: Session, doc: Document) -> int:
    prev_doc_ids = list(
        db.scalars(
            select(Document.id).where(
                func.lower(Document.title) == doc.title.lower(),
                Document.department == doc.department,
                Document.id != doc.id,
                Document.version < doc.version,
            )
        ).all()
    )
    if not prev_doc_ids:
        return 0

    stmt = (
        update(DocumentChunk)
        .where(DocumentChunk.document_id.in_(prev_doc_ids))
        .values(metadata_=DocumentChunk.metadata_.op("||")(cast({"active": False}, JSONB)))
    )
    res = db.execute(stmt)
    return int(res.rowcount or 0)


def ingest_document(
    db: Session,
    document_id: UUID,
    content_bytes: bytes,
    settings: Settings,
    *,
    embedding_client: EmbeddingClient | None = None,
) -> Document:
    """Runs the ingestion pipeline for an existing Document row."""
    doc = db.get(Document, document_id)
    if doc is None:
        raise ValueError(f"Document {document_id} not found.")

    try:
        sections, page_count = extract_document_sections(doc.filename, content_bytes)
        if not sections:
            raise ValueError("No extractable text found in document.")

        # TODO(Phase 6): run services.injection document sanitizer & log injection_events.
        # TODO(Phase 6): run services.pii redactor on extracted sections & store pii_findings.
        pii_found_count = 0

        text_chunks = chunk_sections(
            sections,
            chunk_size_tokens=settings.CHUNK_SIZE_TOKENS,
            chunk_overlap_tokens=settings.CHUNK_OVERLAP_TOKENS,
        )
        if not text_chunks:
            raise ValueError("Document produced zero chunks after parsing.")

        client = embedding_client or EmbeddingClient(settings)
        embed_result = client.embed_texts([chunk.content for chunk in text_chunks])

        # Clear any partial chunks if retrying ingestion for the same document ID.
        db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))

        for chunk, vector in zip(text_chunks, embed_result.vectors, strict=True):
            db.add(
                DocumentChunk(
                    document_id=doc.id,
                    chunk_index=chunk.chunk_index,
                    section_heading=chunk.section_heading,
                    page_number=chunk.page_number,
                    content=chunk.content,
                    token_count=chunk.token_count,
                    embedding=vector,
                    metadata_={
                        "active": True,
                        "version": doc.version,
                        "document_title": doc.title,
                        "department": doc.department.value,
                        "access_level": doc.access_level,
                        "filename": doc.filename,
                    },
                )
            )

        deactivated = _deactivate_previous_versions(db, doc)
        record_embedding_call(db, embed_result)

        doc.page_count = page_count
        doc.pii_found_count = pii_found_count
        doc.status = DocumentStatus.READY

        invalidated = invalidate_department_cache(
            db, doc.department.value, settings.REDIS_URL
        )
        db.commit()
        db.refresh(doc)

        logger.info(
            "Document ingested",
            extra={
                "document_id": str(doc.id),
                "title": doc.title,
                "department": doc.department.value,
                "version": doc.version,
                "chunks_created": len(text_chunks),
                "previous_chunks_deactivated": deactivated,
                "cache_entries_invalidated": invalidated,
            },
        )
        return doc
    except Exception as exc:
        db.rollback()
        failed_doc = db.get(Document, document_id)
        if failed_doc is not None:
            failed_doc.status = DocumentStatus.FAILED
            db.commit()
        logger.error(
            "Document ingestion failed",
            extra={"document_id": str(document_id)},
            exc_info=exc,
        )
        raise


def run_ingestion_background(document_id: UUID, content_bytes: bytes) -> None:
    """Background task wrapper using a standalone database session."""
    settings = get_settings()
    with SessionLocal() as db:
        try:
            ingest_document(db, document_id, content_bytes, settings)
        except Exception:
            # Error and status='failed' are already logged and persisted inside ingest_document.
            return
