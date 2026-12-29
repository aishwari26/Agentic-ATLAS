from __future__ import annotations

import inspect
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.agents import nodes
from app.core.errors import AppError
from app.db.models import ModelCallTier, UserRole
from app.schemas.chat import MessageResponse
from app.services import cache, costs


def _make_unavailable_error() -> AppError:
    params = inspect.signature(AppError.__init__).parameters
    kwargs = {}
    if "code" in params:
        kwargs["code"] = "LLM_PROVIDER_UNAVAILABLE"
    if "message" in params:
        kwargs["message"] = "upstream 429"
    if "status_code" in params:
        kwargs["status_code"] = 503
    if "http_status" in params:
        kwargs["http_status"] = 503
    if kwargs:
        return AppError(**kwargs)
    return AppError("LLM_PROVIDER_UNAVAILABLE", "upstream 429")


def _settings(**overrides):
    defaults = dict(
        CACHE_ENABLED=True,
        CACHE_SIMILARITY_THRESHOLD=0.95,
        CACHE_TTL_SECONDS=86400,
        REDIS_URL="redis://fake:6379/0",
        LARGE_MODEL_NAME="large-test",
        SMALL_MODEL_NAME="small-test",
        PRICE_SMALL_PER_1K_INPUT=0.00015,
        PRICE_SMALL_PER_1K_OUTPUT=0.0006,
        PRICE_LARGE_PER_1K_INPUT=0.0025,
        PRICE_LARGE_PER_1K_OUTPUT=0.01,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _fake_llm(tier: ModelCallTier, name: str):
    return SimpleNamespace(model_tier=tier, model_name=name)


def _fake_deps(**overrides):
    executed = []
    steps = []

    class FakeDB:
        def execute(self, stmt):
            executed.append(stmt)

        def flush(self):
            pass

    def create_step(_db, **kwargs):
        obj = SimpleNamespace(id=uuid4(), **kwargs)
        steps.append(("start", kwargs))
        return obj, 0.0

    def finish_step(_obj, _t0, **kwargs):
        steps.append(("finish", kwargs))

    deps = SimpleNamespace(
        db=FakeDB(),
        settings=_settings(),
        max_tool_iterations=4,
        max_verification_retries=2,
        trace_id=uuid4(),
        user_id=uuid4(),
        user_role="employee",
        large_llm=_fake_llm(ModelCallTier.LARGE, "large-test"),
        small_llm=_fake_llm(ModelCallTier.SMALL, "small-test"),
        pii_token_map={},
        embedding_client=None,
        cache_query_embedding=None,
        cache_query_norm="",
        cache_access_scope=(),
        emit_event=lambda _evt: None,
        next_step_num=lambda: len(steps) + 1,
        create_step=create_step,
        finish_step=finish_step,
        add_cost=lambda _s, _r: {},
    )
    for k, v in overrides.items():
        setattr(deps, k, v)
    return deps, executed, steps


def _stub_rag_factory(called_models: list[str], *, fail_model: str | None = None):
    class StubRAG:
        def __init__(self, llm, system_prompt=""):
            self.llm = llm

        def generate_draft(self, *_a, **_kw):
            called_models.append(self.llm.model_name)
            if fail_model and self.llm.model_name == fail_model:
                raise _make_unavailable_error()
            return SimpleNamespace(
                answer="Grounded answer.",
                citations=[SimpleNamespace(to_dict=lambda: {"title": "HR-06"})],
                invalid_citations=[],
                is_abstention=False,
                llm_result=SimpleNamespace(
                    model_name=self.llm.model_name,
                    prompt_tokens=1000,
                    completion_tokens=500,
                    cost_usd=Decimal("0.000450"),
                ),
            )

    return StubRAG


def test_routing_simple_uses_small_and_records_trace_step(monkeypatch):
    called: list[str] = []
    monkeypatch.setattr(nodes, "GeneralRAGAgent", _stub_rag_factory(called))
    monkeypatch.setattr(nodes, "load_system_prompt_for_route", lambda _r: ("sys", "file"))
    monkeypatch.setattr(nodes, "dict_to_chunk_obj", lambda c: c)
    deps, _, steps = _fake_deps()
    out = nodes.generate_node(
        {"query": "Tell me parental leave days", "route": "hr", "complexity": "simple"}, deps
    )
    assert called == ["small-test"]
    assert out["model_tier_used"] == "small"
    assert steps[0][1]["input_data"]["selected_tier"] == "small"


def test_routing_complex_uses_large_and_records_trace_step(monkeypatch):
    called: list[str] = []
    monkeypatch.setattr(nodes, "GeneralRAGAgent", _stub_rag_factory(called))
    monkeypatch.setattr(nodes, "load_system_prompt_for_route", lambda _r: ("sys", "file"))
    monkeypatch.setattr(nodes, "dict_to_chunk_obj", lambda c: c)
    deps, _, steps = _fake_deps()
    out = nodes.generate_node({"query": "hi", "route": "hr", "complexity": "complex"}, deps)
    assert called == ["large-test"]
    assert out["model_tier_used"] == "large"
    assert steps[1][1]["output_data"]["selected_tier"] == "large"


def test_routing_complex_keeps_large_to_small_fallback(monkeypatch):
    called: list[str] = []
    monkeypatch.setattr(
        nodes, "GeneralRAGAgent", _stub_rag_factory(called, fail_model="large-test")
    )
    monkeypatch.setattr(nodes, "load_system_prompt_for_route", lambda _r: ("sys", "file"))
    monkeypatch.setattr(nodes, "dict_to_chunk_obj", lambda c: c)
    deps, _, steps = _fake_deps()
    out = nodes.generate_node(
        {"query": "Compare policy versions", "route": "hr", "complexity": "complex"}, deps
    )
    assert called == ["large-test", "small-test"]
    assert out["model_tier_used"] == "small"
    assert steps[1][1]["output_data"]["used_fallback_model"] is True


def test_routing_simple_failure_does_not_escalate_to_large(monkeypatch):
    called: list[str] = []
    monkeypatch.setattr(
        nodes, "GeneralRAGAgent", _stub_rag_factory(called, fail_model="small-test")
    )
    monkeypatch.setattr(nodes, "load_system_prompt_for_route", lambda _r: ("sys", "file"))
    monkeypatch.setattr(nodes, "dict_to_chunk_obj", lambda c: c)
    deps, _, _ = _fake_deps()
    with pytest.raises(AppError):
        nodes.generate_node({"query": "Holiday list?", "route": "hr", "complexity": "simple"}, deps)
    assert called == ["small-test"]


def test_cache_hit_skips_llm_and_records_zero_cost(monkeypatch):
    monkeypatch.setattr(
        cache,
        "lookup_cache",
        lambda *_a, **_kw: cache.CacheLookupResult(
            hit=True,
            reason="redis_exact_hit",
            layer="redis_exact",
            cache_key="hr:scope:hash",
            department="hr",
            route="hr",
            model_tier="small",
            answer="Cached HR answer.",
            citations=[{"title": "HR-06"}],
            similarity=1.0,
            query_norm="parental leave notice",
        ),
    )
    deps, executed, steps = _fake_deps()
    out = nodes.cache_lookup_node(
        {"standalone_query": "Parental leave notice?", "allowed_access_levels": ["internal"]}, deps
    )
    assert out["cache_hit"] is True
    assert out["model_tier_used"] == "cache"
    assert out["total_cost_usd"] == "0.000000"
    assert nodes.route_after_cache_lookup(out) == "respond"
    assert len(executed) == 1
    assert steps[1][1]["output_data"]["cost_saved"] is True


def test_blocked_and_restricted_responses_never_cached(monkeypatch):
    stored: list[dict] = []
    monkeypatch.setattr(cache, "store_cache_entry", lambda *_a, **kw: stored.append(kw))
    deps, _, _ = _fake_deps()
    base = {
        "standalone_query": "Bonus rules?",
        "route": "finance",
        "allowed_access_levels": ["internal"],
        "retrieval_found": True,
        "verify_passed": True,
        "draft_is_abstention": False,
        "chunks": [{"document_id": str(uuid4()), "version": 1}],
        "best_draft": {"answer": "Grounded.", "citations": [{"title": "FIN-01"}]},
    }
    for blocked in (
        {"security_blocked": True},
        {"policy_flagged": True},
        {"pii_tokens_count": 2},
        {"injection_blocked_chunks": 1},
        {"verify_passed": False},
        {"draft_is_abstention": True},
        {"pending_approval": {"action": "refund"}},
    ):
        assert nodes.cache_store_node({**base, **blocked}, deps) == {}
    assert stored == []


def test_exact_cost_and_savings_math():
    cfg = _settings()
    small_cost = costs.calculate_token_cost_usd(
        1000,
        500,
        input_rate_per_1k=cfg.PRICE_SMALL_PER_1K_INPUT,
        output_rate_per_1k=cfg.PRICE_SMALL_PER_1K_OUTPUT,
    )
    large_cost = costs.calculate_hypothetical_large_cost(1000, 500, cfg)
    assert small_cost == Decimal("0.000450")
    assert large_cost == Decimal("0.007500")
    assert costs.calculate_routing_savings_usd(1000, 500, small_cost, cfg) == Decimal("0.007050")
    assert costs.calculate_cache_savings_usd(3, Decimal("0.005000")) == Decimal("0.015000")


def test_get_costs_summary_exact_rollup_math():
    now = datetime.now(timezone.utc)
    t_small, t_large, t_cache = uuid4(), uuid4(), uuid4()
    fake_traces = [
        SimpleNamespace(id=t_small, cache_hit=False, model_tier_used="small", created_at=now),
        SimpleNamespace(id=t_large, cache_hit=False, model_tier_used="large", created_at=now),
        SimpleNamespace(id=t_cache, cache_hit=True, model_tier_used="cache", created_at=now),
    ]
    fake_calls = [
        SimpleNamespace(
            trace_id=t_small, model_tier=ModelCallTier.SMALL, prompt_tokens=1000,
            completion_tokens=500, cost_usd=Decimal("0.000450"), latency_ms=300, created_at=now,
        ),
        SimpleNamespace(
            trace_id=t_large, model_tier=ModelCallTier.LARGE, prompt_tokens=1000,
            completion_tokens=500, cost_usd=Decimal("0.007500"), latency_ms=900, created_at=now,
        ),
    ]
    fake_cache_rows = [
        SimpleNamespace(
            query_normalized="parental leave", department="hr", route="hr",
            model_tier="small", hit_count=5, created_at=now,
        )
    ]

    class FakeScalars:
        def __init__(self, items):
            self._items = items
        def all(self):
            return self._items

    seq = [fake_traces, fake_calls, fake_cache_rows]

    class FakeDB:
        def __init__(self):
            self.idx = 0
        def scalars(self, _stmt):
            out = FakeScalars(seq[self.idx])
            self.idx += 1
            return out

    summary = costs.get_costs_summary(FakeDB(), _settings(), days=7)
    assert summary.total_requests == 3
    assert summary.cache_hits == 1
    assert summary.total_cost_usd == "0.007950"
    assert summary.routing_savings_usd == "0.007050"
    assert summary.cache_savings_usd == "0.003975"
    assert summary.total_savings_usd == "0.011025"


def test_message_response_exposes_cache_hit_aliases():
    msg = MessageResponse(
        id=uuid4(), conversation_id=uuid4(), role="assistant",
        content="Cached response", status="complete", cache_hit=True,
        created_at=datetime.now(timezone.utc),
    )
    dumped = msg.model_dump()
    assert dumped["cache_hit"] is True
    assert dumped["cacheHit"] is True


def test_costs_endpoint_requires_admin(monkeypatch):
    from app.api.deps import get_current_user, get_db
    from app.main import app

    monkeypatch.setattr(
        "app.api.costs.get_costs_summary",
        lambda *_a, **_kw: costs.CostsSummaryResponse(
            window_days=30, model_split=costs.ModelSplitSummary()
        ),
    )
    client = TestClient(app)
    non_admin_role = next(r for r in UserRole if r != UserRole.ADMIN)
    app.dependency_overrides[get_db] = lambda: SimpleNamespace()
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), role=non_admin_role, is_active=True
    )
    try:
        assert client.get("/api/costs/summary").status_code == 403
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id=uuid4(), role=UserRole.ADMIN, is_active=True
        )
        res = client.get("/api/costs/summary")
        assert res.status_code == 200
        assert res.json()["window_days"] == 30
    finally:
        app.dependency_overrides.clear()


def test_graph_compiles_with_cache_nodes():
    from app.agents.graph import build_atlas_graph
    from app.agents.state import DEFAULT_RECURSION_LIMIT

    deps, _, _ = _fake_deps()
    compiled = build_atlas_graph(deps)
    node_names = set(compiled.get_graph().nodes.keys())
    assert "cache_lookup" in node_names
    assert "cache_store" in node_names
    assert DEFAULT_RECURSION_LIMIT >= 28
