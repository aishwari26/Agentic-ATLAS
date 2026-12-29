from types import SimpleNamespace
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver

from app.agents.graph import build_atlas_graph, run_atlas_graph
from app.agents.nodes import _needs_memory_rewrite
from app.agents.state import DEFAULT_RECURSION_LIMIT, MAX_TOOL_ITERATIONS, GraphDeps
from app.services.llm import ModelCallTier
from app.services.retrieval import access_levels_for_role, is_version_comparison_query


class _FakeLLM:
    def __init__(self, responses: list[str], tier: ModelCallTier = ModelCallTier.SMALL):
        self.responses = list(responses)
        self.model_tier = tier
        self.calls = 0

    def complete(self, messages, temperature=0.0, max_tokens=500):
        idx = min(self.calls, len(self.responses) - 1)
        self.calls += 1
        return SimpleNamespace(
            content=self.responses[idx],
            prompt_tokens=10,
            completion_tokens=10,
            cost_usd=0.0001,
            model_tier=self.model_tier,
            model_name="fake-model",
            latency_ms=5,
        )


def _make_deps(small_llm, large_llm, *, user_role="employee", max_tool_iterations=MAX_TOOL_ITERATIONS):
    return GraphDeps(
        db=None,
        settings=SimpleNamespace(TOP_K_RERANK=5, MAX_RETRIEVAL_CHUNKS=15, RETRIEVAL_MIN_CONFIDENCE=0.35, ENABLE_RERANKER=False),
        trace_id=uuid4(),
        user_id=uuid4(),
        user_role=user_role,
        large_llm=large_llm,
        small_llm=small_llm,
        max_verification_retries=1,
        max_tool_iterations=max_tool_iterations,
    )


def test_access_levels_for_role():
    assert access_levels_for_role("employee") == ("internal",)
    assert access_levels_for_role("EMPLOYEE") == ("internal",)
    assert access_levels_for_role(None) == ("internal",)
    assert access_levels_for_role("admin") == ("internal", "restricted")


def test_version_comparison_detector():
    assert is_version_comparison_query("Compare the old and new travel policy.") is True
    assert is_version_comparison_query("What changed between v1 and v2?") is True
    assert is_version_comparison_query("What is the hotel cap in Mumbai?") is False


def test_memory_rewrite_trigger():
    history = [{"role": "user", "content": "How many casual leaves do I get?"}]
    assert _needs_memory_rewrite("and for sick leave?", history) is True
    assert _needs_memory_rewrite("How do I reset my corporate VPN password?", history) is False
    assert _needs_memory_rewrite("and for sick leave?", []) is False


def test_specialist_loop_capped_at_4_iterations(monkeypatch):
    import app.agents.hr_agent as hr_mod

    monkeypatch.setattr(
        hr_mod,
        "search_documents_tool",
        lambda *args, **kwargs: {"found": False, "confidence": 0.0, "chunks": [], "reranked": False},
    )
    monkeypatch.setattr(
        hr_mod,
        "rewrite_query_with_llm",
        lambda llm, orig, curr, **kwargs: (f"{orig} retry", _FakeLLM(["x"]).complete([])),
    )

    small = _FakeLLM(['{"route": "hr", "confidence": 0.9, "complexity": "simple", "reason": "leave"}'])
    large = _FakeLLM(["I could not find enough information in the provided Acme Corp documents to answer this question accurately."])
    deps = _make_deps(small, large)
    state, interrupted = run_atlas_graph(
        {
            "query": "nonexistent hr policy question",
            "user_id": str(deps.user_id),
            "user_role": "employee",
            "allowed_access_levels": ["internal"],
            "conversation_id": "conv-loop-cap",
            "trace_id": str(deps.trace_id),
            "history": [],
        },
        deps,
        thread_id="conv-loop-cap",
        recursion_limit=DEFAULT_RECURSION_LIMIT,
        checkpointer=MemorySaver(),
    )
    assert interrupted is None
    assert state["tool_iterations"] == MAX_TOOL_ITERATIONS


def test_phase7_interrupt_and_resume():
    saver = MemorySaver()
    small = _FakeLLM(['{"route": "it", "confidence": 0.9, "complexity": "simple", "reason": "ticket"}'])
    large = _FakeLLM(["ok"])
    deps = _make_deps(small, large)
    graph = build_atlas_graph(deps, checkpointer=saver)
    cfg = {"configurable": {"thread_id": "conv-approval-test"}, "recursion_limit": DEFAULT_RECURSION_LIMIT}

    # Invoke approval_gate directly via graph state update to verify interrupt() + Command(resume=...)
    from langgraph.types import Command
    graph.update_state(
        cfg,
        {
            "query": "Create a VPN ticket",
            "direct_response": True,
            "final_answer": "Ticket proposed.",
            "final_citations": [],
            "pending_approval": {"action": "create_ticket", "summary": "VPN outage"},
        },
        as_node="it_agent",
    )
    paused = graph.invoke(None, config=cfg)
    assert "__interrupt__" in paused

    resumed = graph.invoke(Command(resume={"approved": True, "ticket_number": "ACME-1001"}), config=cfg)
    assert resumed["approval_decision"] == {"approved": True, "ticket_number": "ACME-1001"}
    assert resumed["pending_approval"] is None
