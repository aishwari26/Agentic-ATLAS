from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import redis
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import CacheEntry, Document, DocumentStatus
from app.services.embeddings import EmbeddingClient, record_embedding_call

logger = logging.getLogger(__name__)

_VALID_DEPARTMENTS = frozenset({"hr", "it", "finance", "general"})
_WS_RE = re.compile(r"\s+")
_TRAILING_PUNCT_RE = re.compile(r"[\s?!.,;:]+$")


@dataclass(frozen=True)
class CacheLookupResult:
    hit: bool
    reason: str
    layer: str | None = None
    cache_key: str | None = None
    department: str | None = None
    route: str | None = None
    model_tier: str | None = None
    answer: str | None = None
    citations: list[dict[str, Any]] = field(default_factory=list)
    model_used: str | None = None
    similarity: float = 0.0
    query_embedding: list[float] | None = None
    query_norm: str = ""


def normalize_query(query: str) -> str:
    """Lowercase, collapse whitespace, and strip trailing punctuation without dropping numbers/codes."""
    collapsed = _WS_RE.sub(" ", (query or "").strip().lower())
    return _TRAILING_PUNCT_RE.sub("", collapsed).strip()


def normalize_department(department: str | None) -> str:
    raw = str(getattr(department, "value", department) or "general").strip().lower()
    if raw.endswith("_agent"):
        raw = raw[: -len("_agent")]
    return raw if raw in _VALID_DEPARTMENTS else "general"


def build_access_scope(
    allowed_access_levels: tuple[str, ...] | list[str] | None,
) -> tuple[tuple[str, ...], str]:
    """Return canonical sorted access levels and deterministic short hash (fail-closed)."""
    if allowed_access_levels is None:
        scope = ("internal",)
    else:
        cleaned = sorted(
            {str(lvl).strip().lower() for lvl in allowed_access_levels if str(lvl).strip()}
        )
        if not cleaned:
            return (), ""
        scope = tuple(cleaned)
    digest = hashlib.sha256(",".join(scope).encode("utf-8")).hexdigest()[:12]
    return scope, digest


def build_query_hash(query_normalized: str) -> str:
    return hashlib.sha256(query_normalized.encode("utf-8")).hexdigest()[:24]


def build_cache_key(department: str, scope_hash: str, query_hash: str) -> str:
    return f"{normalize_department(department)}:{scope_hash}:{query_hash}"


def build_redis_key(department: str, scope_hash: str, query_hash: str) -> str:
    # Matches invalidate_department_cache() pattern in ingestion.py: "atlas:cache:{department}:*"
    return f"atlas:cache:{build_cache_key(department, scope_hash, query_hash)}"


def extract_document_versions(chunks: list[dict[str, Any]] | None) -> dict[str, int]:
    """Build {document_id_str: version_int} from retrieved chunks for staleness verification."""
    versions: dict[str, int] = {}
    for ch in chunks or []:
        doc_id = ch.get("document_id")
        ver = ch.get("version")
        if doc_id is None or ver is None:
            continue
        try:
            doc_uuid = str(UUID(str(doc_id)))
            ver_int = int(ver)
        except (ValueError, TypeError):
            continue
        versions[doc_uuid] = max(versions.get(doc_uuid, ver_int), ver_int)
    return versions


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _as_utc(dt: datetime | str | None) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _open_redis(redis_url: str, redis_client: Any = None) -> tuple[Any, bool]:
    if redis_client is not None:
        return redis_client, False
    return (
        redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2),
        True,
    )


def _validate_document_versions(
    db: Session,
    document_versions: dict[str, Any],
    scope_tuple: tuple[str, ...],
) -> bool:
    """Confirm every source document is still READY, same version, and readable in scope_tuple."""
    if not document_versions or not scope_tuple:
        return False
    expected: dict[UUID, int] = {}
    for raw_id, raw_ver in document_versions.items():
        try:
            expected[UUID(str(raw_id))] = int(raw_ver)
        except (ValueError, TypeError):
            return False

    rows = db.execute(
        select(Document.id, Document.version, Document.status, Document.access_level).where(
            Document.id.in_(list(expected.keys()))
        )
    ).all()
    if len(rows) != len(expected):
        return False

    scope_set = set(scope_tuple)
    for doc_id, version, status, access_level in rows:
        status_val = status.value if hasattr(status, "value") else str(status)
        if status_val != DocumentStatus.READY.value:
            return False
        if int(version) != expected[doc_id]:
            return False
        if str(access_level).strip().lower() not in scope_set:
            return False
    return True


def _fetch_pg_exact_entry(
    db: Session,
    scope_hash: str,
    query_hash: str,
    now_utc: datetime,
) -> CacheEntry | None:
    suffix = f":{scope_hash}:{query_hash}"
    stmt = (
        select(CacheEntry)
        .where(
            CacheEntry.cache_key.like(f"%{suffix}"),
            CacheEntry.expires_at > now_utc,
        )
        .order_by(CacheEntry.created_at.desc())
        .limit(1)
    )
    return db.scalars(stmt).first()


def _has_pg_semantic_candidates(
    db: Session,
    scope_tuple: tuple[str, ...],
    now_utc: datetime,
) -> bool:
    try:
        rows = db.scalars(
            select(CacheEntry)
            .where(
                CacheEntry.expires_at > now_utc,
                CacheEntry.embedding.is_not(None),
            )
            .limit(50)
        ).all()
        target = list(scope_tuple)
        return any(list(getattr(r, "access_scope", None) or []) == target for r in rows)
    except Exception:
        return False


def _search_pg_semantic(
    db: Session,
    q_vec: list[float],
    scope_tuple: tuple[str, ...],
    now_utc: datetime,
    threshold: float,
    *,
    limit: int = 10,
) -> tuple[CacheEntry, float] | None:
    """Postgres pgvector semantic fallback when Redis misses or restarts."""
    try:
        bind = db.get_bind() if hasattr(db, "get_bind") else None
        dialect_name = bind.dialect.name if bind is not None else ""
        target = list(scope_tuple)

        if dialect_name == "postgresql":
            dist_col = CacheEntry.embedding.cosine_distance(q_vec).label("distance")
            stmt = (
                select(CacheEntry, dist_col)
                .where(
                    CacheEntry.expires_at > now_utc,
                    CacheEntry.embedding.is_not(None),
                    CacheEntry.access_scope == target,
                )
                .order_by(dist_col.asc())
                .limit(limit)
            )
            rows = db.execute(stmt).all()
            for entry, distance in rows:
                sim = 1.0 - float(distance or 1.0)
                if sim >= threshold:
                    return entry, round(sim, 4)
            return None

        rows = db.scalars(
            select(CacheEntry).where(
                CacheEntry.expires_at > now_utc,
                CacheEntry.embedding.is_not(None),
            )
        ).all()
        best: tuple[CacheEntry, float] | None = None
        for entry in rows:
            if list(getattr(entry, "access_scope", None) or []) != target:
                continue
            cand = getattr(entry, "embedding", None)
            if cand is None:
                continue
            sim = cosine_similarity(q_vec, list(cand))
            if sim >= threshold and (best is None or sim > best[1]):
                best = (entry, round(sim, 4))
        return best
    except Exception as exc:
        logger.warning("Postgres semantic cache search skipped", extra={"error": str(exc)})
        return None


def _increment_hit_count(db: Session, cache_key: str) -> None:
    try:
        db.execute(
            update(CacheEntry)
            .where(CacheEntry.cache_key == cache_key)
            .values(hit_count=CacheEntry.hit_count + 1)
        )
        db.flush()
    except Exception as exc:
        logger.warning(
            "Cache hit_count update skipped", extra={"cache_key": cache_key, "error": str(exc)}
        )


def _delete_pg_entry(db: Session, cache_key: str) -> None:
    try:
        db.execute(delete(CacheEntry).where(CacheEntry.cache_key == cache_key))
        db.flush()
    except Exception as exc:
        logger.warning(
            "Stale Postgres cache eviction skipped",
            extra={"cache_key": cache_key, "error": str(exc)},
        )


def _safe_delete_redis_key(client: Any, redis_key: str) -> None:
    try:
        client.delete(redis_key)
    except Exception as exc:
        logger.warning(
            "Stale Redis cache eviction skipped", extra={"redis_key": redis_key, "error": str(exc)}
        )


def _embed_query_safe(
    query_norm: str,
    settings: Settings,
    db: Session,
    *,
    embedding_client: Any = None,
    trace_id: UUID | None = None,
    trace_step_id: UUID | None = None,
) -> list[float] | None:
    try:
        client = embedding_client or EmbeddingClient(settings)
        res = client.embed_query(query_norm)
        if trace_id is not None:
            record_embedding_call(db, res, trace_id=trace_id, trace_step_id=trace_step_id)
        vectors = getattr(res, "vectors", None) or []
        return list(vectors[0]) if vectors else None
    except Exception as exc:
        logger.warning("Semantic cache embedding skipped", extra={"error": str(exc)})
        return None


def lookup_cache(
    db: Session,
    query: str,
    *,
    allowed_access_levels: tuple[str, ...] | list[str] | None,
    settings: Settings,
    embedding_client: Any = None,
    redis_client: Any = None,
    query_embedding: list[float] | None = None,
    trace_id: UUID | None = None,
    trace_step_id: UUID | None = None,
    embed_on_miss: bool = True,
    max_scan: int = 500,
) -> CacheLookupResult:
    """Hybrid cache lookup: Redis exact -> Postgres exact -> Redis cosine -> Postgres pgvector."""
    if not settings.CACHE_ENABLED:
        return CacheLookupResult(hit=False, reason="disabled")

    query_norm = normalize_query(query)
    if not query_norm:
        return CacheLookupResult(hit=False, reason="empty_query")

    scope_tuple, scope_hash = build_access_scope(allowed_access_levels)
    if not scope_tuple:
        return CacheLookupResult(hit=False, reason="empty_scope", query_norm=query_norm)

    query_hash = build_query_hash(query_norm)
    now_utc = datetime.now(timezone.utc)
    redis_candidates: list[tuple[str, dict[str, Any]]] = []
    client = None
    should_close = False

    try:
        client, should_close = _open_redis(settings.REDIS_URL, redis_client)
        pattern = f"atlas:cache:*:{scope_hash}:*"
        for idx, raw_key in enumerate(client.scan_iter(match=pattern)):
            if idx >= max_scan:
                break
            key_str = raw_key.decode("utf-8") if isinstance(raw_key, bytes) else str(raw_key)
            raw_val = client.get(raw_key)
            if not raw_val:
                continue
            try:
                val_str = raw_val.decode("utf-8") if isinstance(raw_val, bytes) else str(raw_val)
                payload = json.loads(val_str)
            except Exception:
                _safe_delete_redis_key(client, key_str)
                continue

            if list(payload.get("access_scope") or []) != list(scope_tuple):
                continue

            exp = _as_utc(payload.get("expires_at"))
            if exp is not None and exp <= now_utc:
                _safe_delete_redis_key(client, key_str)
                continue

            if payload.get("query_normalized") == query_norm:
                ck = str(payload.get("cache_key") or "")
                doc_vers = payload.get("document_versions") or {}
                if _validate_document_versions(db, doc_vers, scope_tuple):
                    if ck:
                        _increment_hit_count(db, ck)
                    dept = normalize_department(payload.get("department"))
                    return CacheLookupResult(
                        hit=True,
                        reason="redis_exact_hit",
                        layer="redis_exact",
                        cache_key=ck,
                        department=dept,
                        route=str(payload.get("route") or dept),
                        model_tier=str(payload.get("model_tier") or ""),
                        answer=str(payload.get("answer") or ""),
                        citations=list(payload.get("citations") or []),
                        model_used=str(payload.get("model_used") or ""),
                        similarity=1.0,
                        query_norm=query_norm,
                    )
                _safe_delete_redis_key(client, key_str)
                if ck:
                    _delete_pg_entry(db, ck)
                return CacheLookupResult(
                    hit=False,
                    reason="stale_document_version",
                    query_embedding=query_embedding,
                    query_norm=query_norm,
                )

            redis_candidates.append((key_str, payload))
    except Exception as exc:
        logger.warning("Redis cache lookup skipped", extra={"error": str(exc)})
        if client is not None and should_close:
            try:
                client.close()
            except Exception:
                pass
        client = None
        should_close = False

    try:
        pg_row = _fetch_pg_exact_entry(db, scope_hash, query_hash, now_utc)
        if pg_row is not None:
            pg_scope = getattr(pg_row, "access_scope", None)
            if pg_scope is not None and list(pg_scope) != list(scope_tuple):
                pg_row = None
        if pg_row is not None:
            if _validate_document_versions(db, pg_row.document_versions or {}, scope_tuple):
                _increment_hit_count(db, pg_row.cache_key)
                dept = normalize_department(pg_row.department)
                return CacheLookupResult(
                    hit=True,
                    reason="pg_exact_hit",
                    layer="pg_exact",
                    cache_key=pg_row.cache_key,
                    department=dept,
                    route=str(getattr(pg_row, "route", None) or dept),
                    model_tier=str(getattr(pg_row, "model_tier", None) or ""),
                    answer=pg_row.answer,
                    citations=list(pg_row.citations or []),
                    model_used=pg_row.model_used,
                    similarity=1.0,
                    query_norm=query_norm,
                )
            _delete_pg_entry(db, pg_row.cache_key)
            return CacheLookupResult(
                hit=False,
                reason="stale_document_version",
                query_embedding=query_embedding,
                query_norm=query_norm,
            )

        has_pg_cands = False if redis_candidates else _has_pg_semantic_candidates(db, scope_tuple, now_utc)
        q_vec = query_embedding
        if q_vec is None and (redis_candidates or has_pg_cands or embed_on_miss):
            q_vec = _embed_query_safe(
                query_norm,
                settings,
                db,
                embedding_client=embedding_client,
                trace_id=trace_id,
                trace_step_id=trace_step_id,
            )

        threshold = float(settings.CACHE_SIMILARITY_THRESHOLD)

        if q_vec is not None and redis_candidates:
            scored: list[tuple[float, str, dict[str, Any]]] = []
            for key_str, payload in redis_candidates:
                cand_vec = payload.get("embedding")
                if not isinstance(cand_vec, list) or not cand_vec:
                    continue
                sim = cosine_similarity(q_vec, cand_vec)
                if sim >= threshold:
                    scored.append((sim, key_str, payload))
            scored.sort(key=lambda item: item[0], reverse=True)

            for sim, key_str, payload in scored:
                ck = str(payload.get("cache_key") or "")
                doc_vers = payload.get("document_versions") or {}
                if _validate_document_versions(db, doc_vers, scope_tuple):
                    if ck:
                        _increment_hit_count(db, ck)
                    dept = normalize_department(payload.get("department"))
                    return CacheLookupResult(
                        hit=True,
                        reason="redis_semantic_hit",
                        layer="redis_semantic",
                        cache_key=ck,
                        department=dept,
                        route=str(payload.get("route") or dept),
                        model_tier=str(payload.get("model_tier") or ""),
                        answer=str(payload.get("answer") or ""),
                        citations=list(payload.get("citations") or []),
                        model_used=str(payload.get("model_used") or ""),
                        similarity=round(sim, 4),
                        query_embedding=q_vec,
                        query_norm=query_norm,
                    )
                if client is not None:
                    _safe_delete_redis_key(client, key_str)
                if ck:
                    _delete_pg_entry(db, ck)

        if q_vec is not None:
            pg_hit = _search_pg_semantic(db, q_vec, scope_tuple, now_utc, threshold)
            if pg_hit is not None:
                entry, sim = pg_hit
                if _validate_document_versions(db, entry.document_versions or {}, scope_tuple):
                    _increment_hit_count(db, entry.cache_key)
                    dept = normalize_department(entry.department)
                    return CacheLookupResult(
                        hit=True,
                        reason="pg_semantic_hit",
                        layer="pg_semantic",
                        cache_key=entry.cache_key,
                        department=dept,
                        route=str(getattr(entry, "route", None) or dept),
                        model_tier=str(getattr(entry, "model_tier", None) or ""),
                        answer=entry.answer,
                        citations=list(entry.citations or []),
                        model_used=entry.model_used,
                        similarity=sim,
                        query_embedding=q_vec,
                        query_norm=query_norm,
                    )
                _delete_pg_entry(db, entry.cache_key)

        return CacheLookupResult(
            hit=False,
            reason="miss",
            query_embedding=q_vec,
            query_norm=query_norm,
        )
    finally:
        if client is not None and should_close:
            try:
                client.close()
            except Exception:
                pass


def store_cache_entry(
    db: Session,
    *,
    query: str,
    department: str,
    answer: str,
    citations: list[dict[str, Any]],
    model_used: str,
    document_versions: dict[str, int],
    allowed_access_levels: tuple[str, ...] | list[str] | None,
    settings: Settings,
    route: str | None = None,
    model_tier: str | None = None,
    query_embedding: list[float] | None = None,
    embedding_client: Any = None,
    redis_client: Any = None,
    trace_id: UUID | None = None,
    trace_step_id: UUID | None = None,
    commit: bool = False,
) -> str | None:
    """Write-through verified grounded answer to Postgres cache_entries and Redis vector cache."""
    if not settings.CACHE_ENABLED:
        return None
    query_norm = normalize_query(query)
    if not query_norm or not (answer or "").strip():
        return None
    scope_tuple, scope_hash = build_access_scope(allowed_access_levels)
    if not scope_tuple or not document_versions:
        return None

    dept = normalize_department(department)
    clean_route = normalize_department(route or dept)
    clean_tier = str(model_tier or "").strip().lower()[:20] or None
    query_hash = build_query_hash(query_norm)
    cache_key = build_cache_key(dept, scope_hash, query_hash)
    redis_key = build_redis_key(dept, scope_hash, query_hash)
    now_utc = datetime.now(timezone.utc)
    ttl_seconds = int(settings.CACHE_TTL_SECONDS)
    expires_at = now_utc + timedelta(seconds=ttl_seconds)

    q_vec = query_embedding
    if q_vec is None:
        q_vec = _embed_query_safe(
            query_norm,
            settings,
            db,
            embedding_client=embedding_client,
            trace_id=trace_id,
            trace_step_id=trace_step_id,
        )

    clean_citations = list(citations or [])
    clean_model = str(model_used or "unknown")[:150]
    clean_versions = {str(k): int(v) for k, v in document_versions.items()}
    clean_scope = list(scope_tuple)

    try:
        bind = db.get_bind() if hasattr(db, "get_bind") else None
        dialect_name = bind.dialect.name if bind is not None else ""
        row_values = {
            "cache_key": cache_key,
            "query_normalized": query_norm,
            "department": dept,
            "route": clean_route,
            "model_tier": clean_tier,
            "access_scope": clean_scope,
            "embedding": q_vec,
            "answer": answer,
            "citations": clean_citations,
            "model_used": clean_model,
            "document_versions": clean_versions,
            "hit_count": 0,
            "created_at": now_utc,
            "expires_at": expires_at,
        }
        if dialect_name == "postgresql":
            stmt = pg_insert(CacheEntry).values(**row_values)
            update_fields = {k: v for k, v in row_values.items() if k != "cache_key"}
            stmt = stmt.on_conflict_do_update(
                index_elements=[CacheEntry.cache_key],
                set_=update_fields,
            )
            db.execute(stmt)
        else:
            existing = db.scalars(
                select(CacheEntry).where(CacheEntry.cache_key == cache_key)
            ).first()
            if existing is not None:
                for k, v in row_values.items():
                    if k != "cache_key":
                        setattr(existing, k, v)
            else:
                db.add(CacheEntry(**row_values))
        db.flush()
        if commit:
            db.commit()
    except Exception as exc:
        logger.warning(
            "Postgres cache write skipped", extra={"cache_key": cache_key, "error": str(exc)}
        )

    client = None
    should_close = False
    try:
        client, should_close = _open_redis(settings.REDIS_URL, redis_client)
        payload = {
            "cache_key": cache_key,
            "query_normalized": query_norm,
            "department": dept,
            "route": clean_route,
            "model_tier": clean_tier,
            "access_scope": clean_scope,
            "answer": answer,
            "citations": clean_citations,
            "model_used": clean_model,
            "document_versions": clean_versions,
            "embedding": q_vec,
            "expires_at": expires_at.isoformat(),
        }
        client.setex(redis_key, ttl_seconds, json.dumps(payload))
    except Exception as exc:
        logger.warning(
            "Redis cache write skipped", extra={"redis_key": redis_key, "error": str(exc)}
        )
    finally:
        if client is not None and should_close:
            try:
                client.close()
            except Exception:
                pass

    return cache_key
