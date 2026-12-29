from types import SimpleNamespace
from uuid import uuid4

from app.agents import nodes
from app.agents.nodes import load_memory_node, respond_node, verify_node
from app.agents.state import GraphDeps


def _make_deps() -> GraphDeps:
    return GraphDeps(
        db=None,
        settings=SimpleNamespace(),
        trace_id=uuid4(),
        user_id=uuid4(),
        user_role="employee",
        large_llm=SimpleNamespace(),
        small_llm=SimpleNamespace(),
    )


def test_load_memory_node_clears_previous_turn_draft_state():
    stale_state = {
        "query": "How do I troubleshoot VPN connection issues?",
        "history": [],
        "best_draft": {
            "answer": "HR-01 leave balances: Casual 12, Sick 10, Earned 18.",
            "citations": [{"title": "HR-01 Leave Policy", "section": "4.1"}],
        },
        "best_rank": [1.0, 1.0, 0.0, 1.0],
        "draft_answer": "Stale HR draft",
        "draft_citations": [{"title": "HR-01 Leave Policy", "section": "4.1"}],
        "draft_invalid_citations": ["[Bad, Section 1]"],
        "draft_is_abstention": True,
        "verify_passed": True,
        "verify_supported": True,
        "verify_confidence": 1.0,
        "retrieval_found": True,
        "retrieval_confidence": 0.99,
        "pending_tool_action": "stale_action",
        "approval_decision": {"approved": True},
        "final_answer": "Stale HR final",
        "final_citations": [{"title": "HR-01 Leave Policy", "section": "4.1"}],
    }

    updates = load_memory_node(stale_state, _make_deps())

    assert updates["best_draft"] == {}
    assert updates["best_rank"] is None
    assert updates["draft_answer"] == ""
    assert updates["draft_citations"] == []
    assert updates["draft_invalid_citations"] == []
    assert updates["draft_is_abstention"] is False
    assert updates["verify_passed"] is False
    assert updates["verify_supported"] is False
    assert updates["verify_confidence"] == 0.0
    assert updates["retrieval_found"] is False
    assert updates["retrieval_confidence"] == 0.0
    assert updates["pending_tool_action"] == ""
    assert updates["approval_decision"] is None
    assert updates["final_answer"] == ""
    assert updates["final_citations"] == []


def test_turn_two_lower_confidence_never_returns_turn_one_best_draft(monkeypatch):
    class _FakeVerifier:
        def __init__(self, _llm):
            pass

        def verify(self, *_args, **_kwargs):
            return SimpleNamespace(
                passed=True,
                supported=True,
                confidence=0.99,
                invalid_citations=[],
                missing_citations=False,
                unsupported_claims=[],
                llm_result=None,
                to_retry_feedback=lambda: "",
            )

    monkeypatch.setattr(nodes, "VerificationAgent", _FakeVerifier)
    monkeypatch.setattr(nodes, "dict_to_chunk_obj", lambda d: SimpleNamespace(**d))
    deps = _make_deps()

    # Turn 1 left behind a higher-ranked HR-01 answer in checkpoint state
    state = {
        "query": "How do I troubleshoot VPN connection issues?",
        "history": [],
        "best_draft": {
            "answer": "Casual leave: 12 days/year [HR-01 Leave Policy, Section 4.2].",
            "citations": [{"title": "HR-01 Leave Policy", "section": "4.2"}],
        },
        "best_rank": [1.0, 1.0, 0.0, 1.0],
    }

    state.update(load_memory_node(state, deps))

    # Turn 2 generates a fresh VPN draft and passes verification with 0.99 (< 1.0)
    vpn_answer = "Restart the VPN client and check network access [IT-02 VPN Guide, Section 2.1]."
    vpn_citations = [{"title": "IT-02 VPN Guide", "section": "2.1"}]
    state.update(
        {
            "chunks": [{"document_title": "IT-02 VPN Guide", "section_heading": "2.1 Troubleshooting", "content": "Restart VPN."}],
            "draft_answer": vpn_answer,
            "draft_citations": vpn_citations,
            "draft_invalid_citations": [],
            "draft_is_abstention": False,
        }
    )
    state.update(verify_node(state, deps))
    final = respond_node(state, deps)

    assert state["best_rank"] == [1.0, 1.0, 0.0, 0.99]
    assert final["final_answer"] == vpn_answer
    assert final["final_citations"] == vpn_citations
    assert "HR-01" not in final["final_answer"]
