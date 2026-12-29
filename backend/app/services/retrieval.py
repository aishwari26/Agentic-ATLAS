import logging
import math
import re
import threading
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.models import Document, DocumentChunk, DocumentDepartment, DocumentStatus
from app.services.embeddings import EmbeddingClient, record_embedding_call

logger = logging.getLogger(__name__)

from sqlalchemy import literal_column

RRF_K = 60
RERANKER_MODEL_NAME = "cross-encoder/ms-marco-MiniLM-L-6-v2"
_QUERY_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+")
_VERSION_COMPARE_RE = re.compile(
    r"\b(old\s+and\s+new|old\s+vs\.?\s+new|previous\s+version|prior\s+version|"
    r"earlier\s+version|compare\b.{0,40}\b(version|policy|old|new|v1|v2)|"
    r"what\s+changed|diff(?:erence)?s?\s+between|v1\b.{0,20}\bv2|supersede[sd]?)\b",
    re.IGNORECASE,
)

_METADATA_HEADER_LABELS = (
    "document id:",
    "version:",
    "effective date:",
    "department:",
    "owner:",
)

_reranker_lock = threading.Lock()
_reranker_instance: Any = None


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    document_title: str
    department: str
    version: int
    section_heading: str
    page_number: int | None
    content: str
    snippet: str
    score: float
    vector_rank: int | None
    fts_rank: int | None
    rrf_score: float
    rerank_score: float | None
    access_level: str = "internal"


@dataclass(frozen=True)
class RetrievalResult:
    query: str
    chunks: list[RetrievedChunk]
    confidence: float
    found: bool
    reranked: bool


def access_levels_for_role(user_role: str | None) -> tuple[str, ...]:
    """Fail-closed RBAC mapping: only admins may retrieve restricted chunks."""
    if (user_role or "").strip().lower() == "admin":
        return ("internal", "restricted")
    return ("internal",)


def is_version_comparison_query(query: str) -> bool:
    """Detect queries asking to compare old vs. new policy versions."""
    return bool(_VERSION_COMPARE_RE.search(query or ""))


def normalize_sigmoid(raw_score: float) -> float:
    clamped = max(-50.0, min(50.0, float(raw_score)))
    return 1.0 / (1.0 + math.exp(-clamped))


def _is_metadata_header_chunk(content: str) -> bool:
    """Return True for frontmatter-only chunks containing document metadata, not policy text."""
    normalized = " ".join(content.lower().split())
    if len(normalized) > 260:
        return False
    return sum(1 for label in _METADATA_HEADER_LABELS if label in normalized) >= 3


def build_or_tsquery(query: str, max_terms: int = 20) -> str | None:
    """Converts raw text into a safe alphanumeric OR tsquery string."""
    seen: set[str] = set()
    terms: list[str] = []
    for raw in _QUERY_TOKEN_RE.findall(query.lower()):
        if len(raw) == 1 and not raw.isdigit():
            continue
        if raw in seen:
            continue
        seen.add(raw)
        terms.append(raw)
        if len(terms) >= max_terms:
            break
    if not terms:
        return None
    return " | ".join(terms)


def compute_rrf_scores(
    vector_ranked_ids: list[UUID],
    fts_ranked_ids: list[UUID],
    *,
    k: int = RRF_K,
) -> tuple[dict[UUID, float], dict[UUID, int], dict[UUID, int]]:
    vector_ranks: dict[UUID, int] = {
        chunk_id: rank for rank, chunk_id in enumerate(vector_ranked_ids, start=1)
    }
    fts_ranks: dict[UUID, int] = {
        chunk_id: rank for rank, chunk_id in enumerate(fts_ranked_ids, start=1)
    }
    scores: dict[UUID, float] = {}
    for chunk_id in set(vector_ranks) | set(fts_ranks):
        total = 0.0
        if chunk_id in vector_ranks:
            total += 1.0 / (k + vector_ranks[chunk_id])
        if chunk_id in fts_ranks:
            total += 1.0 / (k + fts_ranks[chunk_id])
        scores[chunk_id] = total
    return scores, vector_ranks, fts_ranks


def _get_reranker() -> Any:
    global _reranker_instance
    if _reranker_instance is not None:
        return _reranker_instance
    with _reranker_lock:
        if _reranker_instance is None:
            try:
                from sentence_transformers import CrossEncoder
            except ImportError as exc:
                raise RuntimeError(
                    "ENABLE_RERANKER=true requires 'sentence-transformers'. "
                    "Install it or set ENABLE_RERANKER=false in .env."
                ) from exc
            _reranker_instance = CrossEncoder(RERANKER_MODEL_NAME)
            logger.info("Loaded cross-encoder reranker", extra={"model": RERANKER_MODEL_NAME})
    return _reranker_instance


def _resolve_departments(
    department: str | None, supervisor_confidence: float
) -> list[DocumentDepartment] | None:
    if department is None:
        return None
    normalized = department.strip().lower()
    if normalized == DocumentDepartment.GENERAL.value:
        return [DocumentDepartment.GENERAL]

    try:
        dept_enum = DocumentDepartment(normalized)
    except ValueError:
        return None

    if supervisor_confidence >= 0.8:
        return [dept_enum]
    return [dept_enum, DocumentDepartment.GENERAL]


def retrieve_chunks(
    db: Session,
    query: str,
    *,
    department: str | None = None,
    supervisor_confidence: float = 1.0,
    top_k: int | None = None,
    allowed_access_levels: tuple[str, ...] | None = None,
    include_all_versions: bool = False,
    settings: Settings | None = None,
    embedding_client: EmbeddingClient | None = None,
    query_embedding: list[float] | None = None,
    trace_id: UUID | None = None,
    trace_step_id: UUID | None = None,
) -> RetrievalResult:
    """Hybrid pgvector cosine + Postgres FTS with RRF, RBAC filtering, and optional version diffs."""
    cfg = settings or get_settings()
    clean_query = query.strip()
    if not clean_query:
        return RetrievalResult(query=query, chunks=[], confidence=0.0, found=False, reranked=False)

    # Default fail-closed to internal-only if caller omits RBAC scope.
    effective_access = (
        tuple(allowed_access_levels) if allowed_access_levels is not None else ("internal",)
    )
    if not effective_access:
        return RetrievalResult(
            query=clean_query, chunks=[], confidence=0.0, found=False, reranked=False
        )

    final_k = top_k or cfg.TOP_K_RERANK
    if include_all_versions:
        final_k = max(final_k, 8)
    candidate_k = max(cfg.MAX_RETRIEVAL_CHUNKS, final_k * 3) if include_all_versions else cfg.MAX_RETRIEVAL_CHUNKS
    dept_filter = _resolve_departments(department, supervisor_confidence)

    if query_embedding is None:
        embed_client = embedding_client or EmbeddingClient(cfg)
        embed_res = embed_client.embed_query(clean_query)
        record_embedding_call(db, embed_res, trace_id=trace_id, trace_step_id=trace_step_id)
        query_embedding = embed_res.vectors[0]

    base_filters = [
        Document.status == DocumentStatus.READY,
        Document.access_level.in_(effective_access),
    ]
    if not include_all_versions:
        base_filters.append(func.coalesce(DocumentChunk.metadata_["active"].astext, "true") == "true")
    if dept_filter is not None:
        base_filters.append(Document.department.in_(dept_filter))

    vector_stmt = select(DocumentChunk.id).join(Document, DocumentChunk.document_id == Document.id)
    if not include_all_versions:
        latest_docs = (
            select(
                func.lower(Document.title).label("norm_title"),
                Document.department.label("department"),
                func.max(Document.version).label("max_version"),
            )
            .where(
                Document.status == DocumentStatus.READY,
                Document.access_level.in_(effective_access),
            )
            .group_by(func.lower(Document.title), Document.department)
            .subquery()
        )
        vector_stmt = vector_stmt.join(
            latest_docs,
            (func.lower(Document.title) == latest_docs.c.norm_title)
            & (Document.department == latest_docs.c.department)
            & (Document.version == latest_docs.c.max_version),
        )
    else:
        latest_docs = None

    vector_stmt = (
        vector_stmt.where(*base_filters, DocumentChunk.embedding.is_not(None))
        .order_by(DocumentChunk.embedding.cosine_distance(query_embedding))
        .limit(candidate_k)
    )
    vector_ids = list(db.scalars(vector_stmt).all())

    fts_ids: list[UUID] = []
    ts_expr = build_or_tsquery(clean_query)
    if ts_expr:
        ts_query = func.to_tsquery("english", ts_expr)
        fts_stmt = select(DocumentChunk.id).join(Document, DocumentChunk.document_id == Document.id)
        if latest_docs is not None:
            fts_stmt = fts_stmt.join(
                latest_docs,
                (func.lower(Document.title) == latest_docs.c.norm_title)
                & (Document.department == latest_docs.c.department)
                & (Document.version == latest_docs.c.max_version),
            )
        title_tsv = func.setweight(
            func.to_tsvector("english", func.coalesce(Document.title, "")),
            literal_column("'A'"),
        )
        heading_tsv = func.setweight(
            func.to_tsvector("english", func.coalesce(DocumentChunk.section_heading, "")),
            literal_column("'B'"),
        )
        weighted_tsv = (
            title_tsv.op("||")(heading_tsv).op("||")(
                func.setweight(DocumentChunk.tsv, literal_column("'C'"))
            )
        )
        fts_stmt = (
            fts_stmt.where(
                *base_filters,
                DocumentChunk.tsv.op("@@")(ts_query)
                | title_tsv.op("@@")(ts_query)
                | heading_tsv.op("@@")(ts_query),
            )
            .order_by(func.ts_rank_cd(weighted_tsv, ts_query).desc())
            .limit(candidate_k)
        )
        fts_ids = list(db.scalars(fts_stmt).all())

    if not vector_ids and not fts_ids:
        return RetrievalResult(
            query=clean_query, chunks=[], confidence=0.0, found=False, reranked=False
        )

    rrf_scores, vector_ranks, fts_ranks = compute_rrf_scores(vector_ids, fts_ids, k=RRF_K)
    ordered_ids = sorted(
        rrf_scores.keys(),
        key=lambda cid: (
            -rrf_scores[cid],
            vector_ranks.get(cid, 10**6),
            fts_ranks.get(cid, 10**6),
        ),
    )

    rows = db.execute(
        select(DocumentChunk, Document)
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(
            DocumentChunk.id.in_(ordered_ids),
            Document.access_level.in_(effective_access),
        )
    ).all()
    row_map: dict[UUID, tuple[DocumentChunk, Document]] = {
        chunk.id: (chunk, doc) for chunk, doc in rows
    }

    candidates = [row_map[cid] for cid in ordered_ids if cid in row_map]
    non_metadata_candidates = [
        pair for pair in candidates if not _is_metadata_header_chunk(pair[0].content)
    ]
    if non_metadata_candidates:
        candidates = non_metadata_candidates

    max_possible_rrf = 2.0 / (RRF_K + 1.0)
    used_reranker = False
    scored_items: list[RetrievedChunk] = []

    if cfg.ENABLE_RERANKER and candidates:
        reranker = _get_reranker()
        pairs = [(clean_query, chunk.content) for chunk, _doc in candidates]
        raw_logits = reranker.predict(pairs)
        used_reranker = True
        for (chunk, doc), logit in zip(candidates, raw_logits, strict=True):
            norm_score = normalize_sigmoid(float(logit))
            scored_items.append(
                RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=doc.id,
                    document_title=doc.title,
                    department=doc.department.value,
                    version=doc.version,
                    section_heading=chunk.section_heading or "General",
                    page_number=chunk.page_number,
                    content=chunk.content,
                    snippet=chunk.content[:200],
                    score=round(norm_score, 4),
                    vector_rank=vector_ranks.get(chunk.id),
                    fts_rank=fts_ranks.get(chunk.id),
                    rrf_score=round(rrf_scores[chunk.id], 6),
                    rerank_score=round(norm_score, 4),
                    access_level=doc.access_level,
                )
            )
        scored_items.sort(key=lambda item: -item.score)
    else:
        for chunk, doc in candidates:
            norm_score = min(1.0, rrf_scores[chunk.id] / max_possible_rrf)
            scored_items.append(
                RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=doc.id,
                    document_title=doc.title,
                    department=doc.department.value,
                    version=doc.version,
                    section_heading=chunk.section_heading or "General",
                    page_number=chunk.page_number,
                    content=chunk.content,
                    snippet=chunk.content[:200],
                    score=round(norm_score, 4),
                    vector_rank=vector_ranks.get(chunk.id),
                    fts_rank=fts_ranks.get(chunk.id),
                    rrf_score=round(rrf_scores[chunk.id], 6),
                    rerank_score=None,
                    access_level=doc.access_level,
                )
            )

    # For version comparison queries, interleave buckets so both v1 and v2 stay represented.
    if include_all_versions and len(scored_items) > final_k:
        buckets: dict[tuple[str, int], list[RetrievedChunk]] = {}
        for item in scored_items:
            buckets.setdefault((item.document_title.lower(), item.version), []).append(item)
        if len(buckets) > 1:
            selected: list[RetrievedChunk] = []
            idx = 0
            keys = list(buckets.keys())
            while len(selected) < final_k:
                added = False
                for key in keys:
                    bucket = buckets[key]
                    if idx < len(bucket) and len(selected) < final_k:
                        selected.append(bucket[idx])
                        added = True
                if not added:
                    break
                idx += 1
            top_chunks = selected
        else:
            top_chunks = scored_items[:final_k]
    else:
        top_chunks = scored_items[:final_k]

    confidence = top_chunks[0].score if top_chunks else 0.0
    found = confidence >= cfg.RETRIEVAL_MIN_CONFIDENCE

    return RetrievalResult(
        query=clean_query,
        chunks=top_chunks,
        confidence=confidence,
        found=found,
        reranked=used_reranker,
    )
