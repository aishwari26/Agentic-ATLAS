from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.config import get_settings
from app.core.security import hash_password
from app.db.models import (
    CacheEntry,
    DocumentChunk,
    DocumentDepartment,
    DocumentStatus,
    ModelCall,
    ModelCallTier,
    User,
    UserRole,
)
from app.services.embeddings import EmbeddingResult
from app.services.ingestion import create_document_record, ingest_document
from app.services.retrieval import retrieve_chunks


class _DeterministicTestEmbedder:
    """Test-only embedder producing unit-length 1536-dim vectors from topic keywords."""

    def __init__(self, dim: int = 1536) -> None:
        self._dim = dim

    def _vec(self, text: str) -> list[float]:
        low = text.lower()
        vec = [0.0] * self._dim
        if "casual" in low or "leave" in low:
            vec[0] = 1.0
        elif "hotel" in low or "travel" in low or "metro" in low:
            vec[1] = 1.0
        else:
            vec[2] = 1.0
        return vec

    def embed_texts(self, texts: list[str]) -> EmbeddingResult:
        return EmbeddingResult(
            vectors=[self._vec(t) for t in texts],
            prompt_tokens=max(1, len(texts) * 10),
            latency_ms=5,
            model_name="test-embedder",
            cost_usd=Decimal("0.000001"),
        )

    def embed_query(self, query: str) -> EmbeddingResult:
        return self.embed_texts([query])


def _make_user(db: Session, role: UserRole) -> User:
    user = User(
        email=f"doc-{role.value}-{uuid4().hex[:8]}@acme-demo.com",
        hashed_password=hash_password("Demo@12345"),
        full_name="Doc Test User",
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_employee_forbidden_on_document_endpoints(client: TestClient, db_session: Session) -> None:
    emp = _make_user(db_session, UserRole.EMPLOYEE)
    client.app.dependency_overrides[get_current_user] = lambda: emp  # type: ignore[union-attr]
    try:
        assert client.get("/api/documents").status_code == 403
        assert client.get(f"/api/documents/{uuid4()}").status_code == 403
        assert client.delete(f"/api/documents/{uuid4()}").status_code == 403
        resp = client.post(
            "/api/documents/upload",
            files={"file": ("a.md", b"# Hi", "text/markdown")},
            data={"title": "Test", "department": "hr"},
        )
        assert resp.status_code == 403
    finally:
        client.app.dependency_overrides.pop(get_current_user, None)  # type: ignore[union-attr]


def test_upload_endpoint_queues_background_and_validates(
    client: TestClient, db_session: Session
) -> None:
    admin = _make_user(db_session, UserRole.ADMIN)
    client.app.dependency_overrides[get_current_user] = lambda: admin  # type: ignore[union-attr]
    try:
        with patch("app.api.documents.run_ingestion_background") as mock_bg:
            resp = client.post(
                "/api/documents/upload",
                files={"file": ("HR-01.md", b"# Leave\n\n## 4.2 Casual\n12 days.", "text/markdown")},
                data={"title": "HR-01 Leave Policy", "department": "hr"},
            )
            assert resp.status_code == 202
            body = resp.json()
            assert body["status"] == "processing"
            mock_bg.assert_called_once()

        bad_resp = client.post(
            "/api/documents/upload",
            files={"file": ("malware.exe", b"nope", "application/octet-stream")},
            data={"title": "Bad File", "department": "it"},
        )
        assert bad_resp.status_code == 422
        assert bad_resp.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"
    finally:
        client.app.dependency_overrides.pop(get_current_user, None)  # type: ignore[union-attr]


def test_ingest_hybrid_retrieve_versioning_and_delete(
    client: TestClient, db_session: Session
) -> None:
    admin = _make_user(db_session, UserRole.ADMIN)
    cfg = get_settings().model_copy(update={"ENABLE_RERANKER": False})
    embedder = _DeterministicTestEmbedder(cfg.EMBEDDING_DIMENSION)

    # Seed a cache entry that must be invalidated on finance doc ingest & delete.
    db_session.add(
        CacheEntry(
            cache_key=f"travel-{uuid4().hex[:8]}",
            query_normalized="hotel cap metro",
            department="finance",
            answer="old cached answer",
            citations=[],
            model_used="small",
            document_versions={},
            hit_count=0,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        )
    )
    db_session.commit()

    v1_bytes = (
        "# FIN-02 Travel Policy\n\n"
        "## 2.1 Hotel Cap\nOld v1 hotel cap is 4,500 INR per night in metro cities.\n"
    ).encode("utf-8")
    v1_doc = create_document_record(
        db_session,
        filename="FIN-02_travel_policy.md",
        title="FIN-02 Travel Policy Test",
        department=DocumentDepartment.FINANCE,
        content_bytes=v1_bytes,
        uploaded_by=admin.id,
    )
    ingest_document(db_session, v1_doc.id, v1_bytes, cfg, embedding_client=embedder)  # type: ignore[arg-type]
    assert v1_doc.status == DocumentStatus.READY
    assert v1_doc.version == 1

    # Cache entry should have been cleared by finance ingestion.
    remaining_cache = db_session.scalars(
        select(CacheEntry).where(CacheEntry.department == "finance")
    ).all()
    assert remaining_cache == []

    # Re-upload v2 of the same title/department -> v1 chunks deactivated.
    v2_bytes = (
        "# FIN-02 Travel Policy\n\n"
        "## 2.1 Hotel Cap\nCurrent v2 hotel cap is 6,000 INR per night in metro cities.\n"
    ).encode("utf-8")
    v2_doc = create_document_record(
        db_session,
        filename="FIN-02_travel_policy.md",
        title="FIN-02 Travel Policy Test",
        department=DocumentDepartment.FINANCE,
        content_bytes=v2_bytes,
        uploaded_by=admin.id,
    )
    ingest_document(db_session, v2_doc.id, v2_bytes, cfg, embedding_client=embedder)  # type: ignore[arg-type]
    assert v2_doc.version == 2

    v1_chunks = db_session.scalars(
        select(DocumentChunk).where(DocumentChunk.document_id == v1_doc.id)
    ).all()
    assert v1_chunks and all(c.metadata_.get("active") is False for c in v1_chunks)

    # Hybrid retrieval must return v2 only.
    res = retrieve_chunks(
        db_session,
        "What is the hotel cap in metro cities?",
        department="finance",
        supervisor_confidence=0.95,
        settings=cfg,
        embedding_client=embedder,  # type: ignore[arg-type]
    )
    assert res.found is True
    assert res.chunks
    assert res.chunks[0].document_id == v2_doc.id
    assert "6,000 INR" in res.chunks[0].content

    # Embedding model calls were logged.
    calls = db_session.scalars(
        select(ModelCall).where(ModelCall.model_tier == ModelCallTier.EMBEDDING)
    ).all()
    assert len(calls) >= 2

    # Admin GET list, GET detail, DELETE endpoints.
    client.app.dependency_overrides[get_current_user] = lambda: admin  # type: ignore[union-attr]
    try:
        listing = client.get("/api/documents")
        assert listing.status_code == 200
        assert any(item["id"] == str(v2_doc.id) for item in listing.json())

        detail = client.get(f"/api/documents/{v2_doc.id}")
        assert detail.status_code == 200
        djson = detail.json()
        assert djson["version"] == 2
        assert djson["active_chunk_count"] >= 1
        assert djson["injection_flag"] is False
        assert djson["pii_summary"] == []

        deleted = client.delete(f"/api/documents/{v2_doc.id}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True

        missing = client.get(f"/api/documents/{v2_doc.id}")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "DOCUMENT_NOT_FOUND"
    finally:
        client.app.dependency_overrides.pop(get_current_user, None)  # type: ignore[union-attr]
