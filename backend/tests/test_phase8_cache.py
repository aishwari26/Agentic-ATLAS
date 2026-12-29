from __future__ import annotations

import fnmatch
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.services import cache
from app.services.llm import _classify_429_error, _sanitize_error_detail


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def setex(self, key: str, ttl: int, value: str) -> None:
        self.store[key] = value
        self.ttls[key] = ttl

    def get(self, key: str | bytes) -> bytes | None:
        k = key.decode("utf-8") if isinstance(key, bytes) else key
        val = self.store.get(k)
        return val.encode("utf-8") if val is not None else None

    def delete(self, key: str | bytes) -> int:
        k = key.decode("utf-8") if isinstance(key, bytes) else key
        return 1 if self.store.pop(k, None) is not None else 0

    def scan_iter(self, match: str = "*"):
        for k in list(self.store.keys()):
            if fnmatch.fnmatch(k, match):
                yield k.encode("utf-8")

    def close(self) -> None:
        pass


class FakeEmbedClient:
    def __init__(self, vec: list[float]) -> None:
        self.vec = vec
        self.calls = 0

    def embed_query(self, _text: str):
        self.calls += 1
        return SimpleNamespace(vectors=[self.vec])


def _settings(**overrides):
    defaults = dict(
        CACHE_ENABLED=True,
        CACHE_SIMILARITY_THRESHOLD=0.95,
        CACHE_TTL_SECONDS=86400,
        REDIS_URL="redis://fake:6379/0",
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_normalize_query_and_access_scope():
    assert cache.normalize_query("  How Do I Apply?!  ") == "how do i apply"
    assert cache.normalize_query("HR-06 limit for 2026?") == "hr-06 limit for 2026"
    s1, h1 = cache.build_access_scope(["restricted", "internal", "Internal"])
    s2, h2 = cache.build_access_scope(("internal", "restricted"))
    assert s1 == ("internal", "restricted") == s2
    assert h1 == h2 and len(h1) == 12
    assert cache.build_access_scope(None)[0] == ("internal",)
    assert cache.build_access_scope([]) == ((), "")


def test_cosine_similarity_edge_cases():
    assert round(cache.cosine_similarity([1.0, 0.0], [1.0, 0.0]), 4) == 1.0
    assert round(cache.cosine_similarity([1.0, 0.0], [0.0, 1.0]), 4) == 0.0
    assert cache.cosine_similarity([1.0, 2.0], [1.0]) == 0.0
    assert cache.cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0


def test_redis_key_matches_ingestion_invalidation_pattern():
    _, scope_hash = cache.build_access_scope(("internal",))
    q_hash = cache.build_query_hash("how do i apply for parental leave")
    r_key = cache.build_redis_key("hr", scope_hash, q_hash)
    assert fnmatch.fnmatch(r_key, "atlas:cache:hr:*")
    assert fnmatch.fnmatch(r_key, "atlas:cache:*")
    assert not fnmatch.fnmatch(r_key, "atlas:cache:finance:*")


def test_lookup_redis_exact_hit_skips_embedding(monkeypatch):
    r = FakeRedis()
    embed = FakeEmbedClient([1.0, 0.0, 0.0])
    doc_id = str(uuid4())
    hits: list[str] = []
    monkeypatch.setattr(cache, "_validate_document_versions", lambda *_a: True)
    monkeypatch.setattr(cache, "_increment_hit_count", lambda _db, k: hits.append(k))
    monkeypatch.setattr(cache, "_fetch_pg_exact_entry", lambda *_a: None)

    ck = cache.store_cache_entry(
        SimpleNamespace(),
        query="How do I apply for parental leave?",
        department="hr",
        answer="Notify HR 60 days ahead via Acme People.",
        citations=[{"document_title": "HR-06 Parental Leave"}],
        model_used="gemini-helium",
        document_versions={doc_id: 1},
        allowed_access_levels=("internal",),
        settings=_settings(),
        query_embedding=[1.0, 0.0, 0.0],
        redis_client=r,
    )
    assert ck is not None

    res = cache.lookup_cache(
        SimpleNamespace(),
        "how do i apply for parental leave",
        allowed_access_levels=("internal",),
        settings=_settings(),
        embedding_client=embed,
        redis_client=r,
    )
    assert res.hit is True
    assert res.layer == "redis_exact"
    assert res.similarity == 1.0
    assert res.department == "hr"
    assert embed.calls == 0
    assert hits == [ck]


def test_lookup_redis_semantic_hit_and_threshold(monkeypatch):
    r = FakeRedis()
    doc_id = str(uuid4())
    monkeypatch.setattr(cache, "_validate_document_versions", lambda *_a: True)
    monkeypatch.setattr(cache, "_increment_hit_count", lambda *_a: None)
    monkeypatch.setattr(cache, "_fetch_pg_exact_entry", lambda *_a: None)

    cache.store_cache_entry(
        SimpleNamespace(),
        query="How do I apply for parental leave?",
        department="hr",
        answer="Notify HR 60 days ahead via Acme People.",
        citations=[],
        model_used="gemini-helium",
        document_versions={doc_id: 1},
        allowed_access_levels=("internal",),
        settings=_settings(),
        query_embedding=[1.0, 0.0, 0.0],
        redis_client=r,
    )

    near_embed = FakeEmbedClient([0.99, 0.14, 0.0])  # cosine ~0.9901 >= 0.95
    hit = cache.lookup_cache(
        SimpleNamespace(),
        "Steps to request parental leave at Acme",
        allowed_access_levels=("internal",),
        settings=_settings(),
        embedding_client=near_embed,
        redis_client=r,
    )
    assert hit.hit is True
    assert hit.layer == "redis_semantic"
    assert hit.similarity >= 0.95
    assert near_embed.calls == 1

    far_embed = FakeEmbedClient([0.5, 0.866, 0.0])  # cosine ~0.5 < 0.95
    miss = cache.lookup_cache(
        SimpleNamespace(),
        "How do I reset my VPN password?",
        allowed_access_levels=("internal",),
        settings=_settings(),
        embedding_client=far_embed,
        redis_client=r,
    )
    assert miss.hit is False
    assert miss.reason == "miss"
    assert miss.query_embedding == [0.5, 0.866, 0.0]


def test_lookup_rbac_scope_isolation(monkeypatch):
    r = FakeRedis()
    doc_id = str(uuid4())
    monkeypatch.setattr(cache, "_validate_document_versions", lambda *_a: True)
    monkeypatch.setattr(cache, "_increment_hit_count", lambda *_a: None)
    monkeypatch.setattr(cache, "_fetch_pg_exact_entry", lambda *_a: None)

    cache.store_cache_entry(
        SimpleNamespace(),
        query="Executive bonus pool?",
        department="finance",
        answer="Confidential bonus summary.",
        citations=[],
        model_used="gemini-helium",
        document_versions={doc_id: 1},
        allowed_access_levels=("internal", "confidential"),
        settings=_settings(),
        query_embedding=[1.0, 0.0],
        redis_client=r,
    )

    emp_res = cache.lookup_cache(
        SimpleNamespace(),
        "Executive bonus pool?",
        allowed_access_levels=("internal",),
        settings=_settings(),
        embedding_client=FakeEmbedClient([1.0, 0.0]),
        redis_client=r,
    )
    assert emp_res.hit is False


def test_lookup_rejects_stale_document_version_and_evicts(monkeypatch):
    r = FakeRedis()
    doc_id = str(uuid4())
    deleted_pg: list[str] = []
    monkeypatch.setattr(cache, "_validate_document_versions", lambda *_a: False)
    monkeypatch.setattr(cache, "_delete_pg_entry", lambda _db, k: deleted_pg.append(k))
    monkeypatch.setattr(cache, "_fetch_pg_exact_entry", lambda *_a: None)

    ck = cache.store_cache_entry(
        SimpleNamespace(),
        query="Parental leave notice?",
        department="hr",
        answer="Old policy.",
        citations=[],
        model_used="gemini-helium",
        document_versions={doc_id: 1},
        allowed_access_levels=("internal",),
        settings=_settings(),
        query_embedding=[1.0, 0.0],
        redis_client=r,
    )
    assert len(r.store) == 1

    res = cache.lookup_cache(
        SimpleNamespace(),
        "Parental leave notice?",
        allowed_access_levels=("internal",),
        settings=_settings(),
        redis_client=r,
    )
    assert res.hit is False
    assert res.reason == "stale_document_version"
    assert len(r.store) == 0
    assert deleted_pg == [ck]


def test_validate_document_versions_blocks_tightened_access_level():
    doc_id = uuid4()

    class FakeResult:
        def all(self):
            return [(doc_id, 1, "ready", "confidential")]

    class FakeDB:
        def execute(self, _stmt):
            return FakeResult()

    assert cache._validate_document_versions(FakeDB(), {str(doc_id): 1}, ("internal",)) is False
    assert cache._validate_document_versions(FakeDB(), {str(doc_id): 1}, ("internal", "confidential")) is True


def test_lookup_pg_exact_fallback_when_redis_empty(monkeypatch):
    r = FakeRedis()
    doc_id = str(uuid4())
    hits: list[str] = []
    pg_entry = SimpleNamespace(
        cache_key="hr:abc:def",
        department="hr",
        answer="From Postgres fallback.",
        citations=[{"document_title": "HR-06"}],
        model_used="gemini-helium",
        document_versions={doc_id: 1},
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    monkeypatch.setattr(cache, "_fetch_pg_exact_entry", lambda *_a: pg_entry)
    monkeypatch.setattr(cache, "_validate_document_versions", lambda *_a: True)
    monkeypatch.setattr(cache, "_increment_hit_count", lambda _db, k: hits.append(k))

    embed = FakeEmbedClient([1.0, 0.0])
    res = cache.lookup_cache(
        SimpleNamespace(),
        "Parental leave notice?",
        allowed_access_levels=("internal",),
        settings=_settings(),
        embedding_client=embed,
        redis_client=r,
    )
    assert res.hit is True
    assert res.layer == "pg_exact"
    assert res.answer == "From Postgres fallback."
    assert embed.calls == 0
    assert hits == ["hr:abc:def"]


def test_store_cache_entry_skips_empty_scope_or_ungrounded():
    r = FakeRedis()
    assert (
        cache.store_cache_entry(
            SimpleNamespace(),
            query="Hello",
            department="general",
            answer="Hi!",
            citations=[],
            model_used="gemini-helium",
            document_versions={},
            allowed_access_levels=("internal",),
            settings=_settings(),
            redis_client=r,
        )
        is None
    )
    assert (
        cache.store_cache_entry(
            SimpleNamespace(),
            query="Secret?",
            department="hr",
            answer="Answer.",
            citations=[],
            model_used="gemini-helium",
            document_versions={str(uuid4()): 1},
            allowed_access_levels=(),
            settings=_settings(),
            redis_client=r,
        )
        is None
    )
    assert len(r.store) == 0


def test_llm_429_daily_quota_and_retry_after_classification():
    daily_resp = SimpleNamespace(
        text="Rate limit reached for tokens per day (TPD): Limit 100000",
        headers={"retry-after": "5"},
    )
    kind, msg = _classify_429_error("openai/gpt-oss-20b", daily_resp)
    assert kind == "quota"
    assert "quota exhausted (HTTP 429)" in msg
    assert "retry_after=5" in msg
    assert "tokens per day" in msg

    long_retry_resp = SimpleNamespace(
        text="Rate limit reached on tokens per minute (TPM)",
        headers={"Retry-After": "120"},
    )
    kind2, msg2 = _classify_429_error("openai/gpt-oss-20b", long_retry_resp)
    assert kind2 == "quota"
    assert "retry_after=120" in msg2


def test_llm_429_transient_preserves_detail_and_redacts_secrets():
    raw = "Rate limit per minute (TPM) exceeded for key sk-1234567890abcdef and gsk_abcdef1234567890 Bearer tok_xyz123"
    cleaned = _sanitize_error_detail(raw)
    assert "sk-1234567890abcdef" not in cleaned
    assert "gsk_abcdef1234567890" not in cleaned
    assert "tok_xyz123" not in cleaned
    assert "[REDACTED]" in cleaned

    resp = SimpleNamespace(text=raw, headers={"retry-after": "3"})
    kind, msg = _classify_429_error("openai/gpt-oss-20b", resp)
    assert kind == "transient"
    assert "returned HTTP 429" in msg
    assert "retry_after=3" in msg
    assert "sk-1234567890abcdef" not in msg
