from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.agents import nodes
from app.agents.nodes import generate_node
from app.agents.state import GraphDeps
from app.core.errors import AppError
from app.prompts import rag_general
from app.prompts.rag_general import RAG_SYSTEM_PROMPT, load_system_prompt_for_route
from app.services.llm import ModelCallTier


class _CapturingLLM:
    def __init__(self, tier: ModelCallTier, *, fail_unavailable: bool = False):
        self.model_tier = tier
        self.model_name = f"fake-{tier.value}"
        self.fail_unavailable = fail_unavailable
        self.captured_messages: list[list[dict[str, str]]] = []

    def complete(self, messages, temperature=0.0, max_tokens=500):
        if self.fail_unavailable:
            raise AppError(503, "LLM_PROVIDER_UNAVAILABLE", "quota exhausted")
        self.captured_messages.append(messages)
        return SimpleNamespace(
            content="Grounded answer [HR-01 Leave Policy, Section 1.1]",
            prompt_tokens=10,
            completion_tokens=10,
            cost_usd=0.0001,
            model_tier=self.model_tier,
            model_name=self.model_name,
            latency_ms=5,
        )


def _sample_chunk() -> dict:
    return {
        "chunk_id": str(uuid4()),
        "document_title": "HR-01 Leave Policy",
        "section_heading": "1.1 Overview",
        "content": "Synthetic policy excerpt.",
        "version": 1,
        "page_number": 1,
    }


def _make_deps(large_llm, small_llm, step_log: dict):
    def create_step(_db, **kwargs):
        step_log["input_data"] = kwargs["input_data"]
        return SimpleNamespace(id=uuid4()), 0.0

    def finish_step(_step, _t0, **kwargs):
        step_log["output_data"] = kwargs["output_data"]

    return GraphDeps(
        db=None,
        settings=SimpleNamespace(),
        trace_id=uuid4(),
        user_id=uuid4(),
        user_role="employee",
        large_llm=large_llm,
        small_llm=small_llm,
        create_step=create_step,
        finish_step=finish_step,
    )


def test_prompt_loader_returns_distinct_prompts_and_rules():
    prompts = {}
    for route in ("hr", "it", "finance"):
        text, source = load_system_prompt_for_route(route)
        assert source == f"{route}.txt"
        assert text != RAG_SYSTEM_PROMPT
        assert "You are ATLAS, the internal enterprise knowledge assistant" not in text
        prompts[route] = text

    assert len(set(prompts.values())) == 3

    # HR: personal data protection
    assert "HR Specialist Agent" in prompts["hr"]
    assert "personal data" in prompts["hr"].lower()

    # IT: troubleshoot first + skip troubleshooting on outage
    it_lower = prompts["it"].lower()
    assert "IT Specialist Agent" in prompts["it"]
    assert "troubleshoot" in it_lower
    assert "outage" in it_lower
    assert "skip troubleshooting" in it_lower

    # Finance: strict numeric citation + refuse when unsure
    fin_lower = prompts["finance"].lower()
    assert "Finance Specialist Agent" in prompts["finance"]
    assert "citation of numbers" in fin_lower
    assert "refuse when unsure" in fin_lower

    # General route keeps RAG_SYSTEM_PROMPT
    for general_route in ("general", "", None):
        text, source = load_system_prompt_for_route(general_route)
        assert source == "RAG_SYSTEM_PROMPT"
        assert text == RAG_SYSTEM_PROMPT


def test_missing_or_empty_specialist_prompt_fails_loudly(monkeypatch, tmp_path):
    monkeypatch.setattr(rag_general, "PROMPTS_DIR", tmp_path)

    with pytest.raises(FileNotFoundError):
        load_system_prompt_for_route("hr")

    (tmp_path / "finance.txt").write_text("   \n  ", encoding="utf-8")
    with pytest.raises(ValueError):
        load_system_prompt_for_route("finance")


@pytest.mark.parametrize(
    "route,expected_source,expected_marker",
    [
        ("hr", "hr.txt", "HR Specialist Agent"),
        ("it", "it.txt", "IT Specialist Agent"),
        ("finance", "finance.txt", "Finance Specialist Agent"),
        ("general", "RAG_SYSTEM_PROMPT", "You are ATLAS, the internal enterprise knowledge assistant"),
    ],
)
def test_generate_node_loads_route_specific_prompt(
    monkeypatch, route, expected_source, expected_marker
):
    monkeypatch.setattr(nodes, "dict_to_chunk_obj", lambda d: SimpleNamespace(**d))
    large = _CapturingLLM(ModelCallTier.LARGE)
    small = _CapturingLLM(ModelCallTier.SMALL)
    step_log: dict = {}
    deps = _make_deps(large, small, step_log)

    state = {
        "query": "Test policy question",
        "route": route,
        "route_node": f"{route}_agent",
        "chunks": [_sample_chunk()],
        "history": [],
    }
    generate_node(state, deps)

    assert len(large.captured_messages) == 1
    system_msg = large.captured_messages[0][0]["content"]
    expected_text, _ = load_system_prompt_for_route(route)
    assert system_msg == expected_text
    assert expected_marker in system_msg
    if route in ("hr", "it", "finance"):
        assert system_msg != RAG_SYSTEM_PROMPT
        assert "You are ATLAS, the internal enterprise knowledge assistant" not in system_msg

    assert step_log["input_data"]["prompt_source"] == expected_source
    assert step_log["output_data"]["prompt_source"] == expected_source


def test_generate_node_fallback_preserves_specialist_prompt(monkeypatch):
    monkeypatch.setattr(nodes, "dict_to_chunk_obj", lambda d: SimpleNamespace(**d))
    large = _CapturingLLM(ModelCallTier.LARGE, fail_unavailable=True)
    small = _CapturingLLM(ModelCallTier.SMALL)
    step_log: dict = {}
    deps = _make_deps(large, small, step_log)

    state = {
        "query": "VPN is down with an outage",
        "route": "it",
        "route_node": "it_agent",
        "chunks": [_sample_chunk()],
        "history": [],
    }
    result = generate_node(state, deps)

    assert result["model_tier_used"] == "small"
    assert len(small.captured_messages) == 1
    system_msg = small.captured_messages[0][0]["content"]
    expected_it, _ = load_system_prompt_for_route("it")
    assert system_msg == expected_it
    assert system_msg != RAG_SYSTEM_PROMPT
    assert step_log["output_data"]["used_fallback_model"] is True
    assert step_log["output_data"]["prompt_source"] == "it.txt"
