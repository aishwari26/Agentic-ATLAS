from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.agents.nodes import (
    route_after_cache_lookup,
    approval_gate_node,
    cache_lookup_node,
    cache_store_node,
    finance_node,
    general_node,
    generate_node,
    hr_node,
    injection_check_node,
    it_node,
    load_memory_node,
    pii_detokenize_node,
    pii_redact_chunks_node,
    pii_tokenize_node,
    policy_check_post_node,
    policy_check_pre_node,
    respond_node,
    retry_node,
    route_after_injection,
    route_after_policy_post,
    route_after_policy_pre,
    route_after_redact_chunks,
    route_after_specialist,
    route_after_verify,
    route_from_supervisor,
    supervisor_node,
    verify_node,
)
from app.agents.state import DEFAULT_RECURSION_LIMIT, AtlasState, GraphDeps

DEFAULT_CHECKPOINTER = MemorySaver()


def build_atlas_graph(deps: GraphDeps, *, checkpointer: Any = None):
    """LangGraph StateGraph with Phase 6 guardrails, specialist routing, verification loop, and Phase 7 hook."""
    builder = StateGraph(AtlasState)

    builder.add_node("injection_check", lambda s: injection_check_node(s, deps))
    builder.add_node("pii_tokenize", lambda s: pii_tokenize_node(s, deps))
    builder.add_node("load_memory", lambda s: load_memory_node(s, deps))
    builder.add_node("cache_lookup", lambda s: cache_lookup_node(s, deps))
    builder.add_node("supervisor", lambda s: supervisor_node(s, deps))
    builder.add_node("hr_agent", lambda s: hr_node(s, deps))
    builder.add_node("it_agent", lambda s: it_node(s, deps))
    builder.add_node("finance_agent", lambda s: finance_node(s, deps))
    builder.add_node("general_agent", lambda s: general_node(s, deps))
    builder.add_node("pii_redact_chunks", lambda s: pii_redact_chunks_node(s, deps))
    builder.add_node("policy_check_pre", lambda s: policy_check_pre_node(s, deps))
    builder.add_node("generate", lambda s: generate_node(s, deps))
    builder.add_node("verify", lambda s: verify_node(s, deps))
    builder.add_node("retry", lambda s: retry_node(s, deps))
    builder.add_node("policy_check_post", lambda s: policy_check_post_node(s, deps))
    builder.add_node("pii_detokenize", lambda s: pii_detokenize_node(s, deps))
    builder.add_node("approval_gate", lambda s: approval_gate_node(s, deps))
    builder.add_node("cache_store", lambda s: cache_store_node(s, deps))
    builder.add_node("respond", lambda s: respond_node(s, deps))

    builder.add_edge(START, "injection_check")
    builder.add_conditional_edges(
        "injection_check",
        route_after_injection,
        {"pii_tokenize": "pii_tokenize", "respond": "respond"},
    )
    builder.add_edge("pii_tokenize", "load_memory")
    builder.add_edge("load_memory", "cache_lookup")
    builder.add_conditional_edges("cache_lookup", route_after_cache_lookup, {"respond": "respond", "supervisor": "supervisor"})
    builder.add_conditional_edges(
        "supervisor",
        route_from_supervisor,
        {
            "hr_agent": "hr_agent",
            "it_agent": "it_agent",
            "finance_agent": "finance_agent",
            "general_agent": "general_agent",
        },
    )

    def _route_after_specialist_hitl(s: AtlasState, cap: int) -> str:
        if s.get("security_blocked"):
            return "respond"
        if s.get("pending_approval"):
            return "approval_gate"
        return route_after_specialist(s, cap)

    specialist_targets = {
        "hr_agent": "hr_agent",
        "it_agent": "it_agent",
        "finance_agent": "finance_agent",
        "general_agent": "general_agent",
        "pii_redact_chunks": "pii_redact_chunks",
        "policy_check_post": "policy_check_post",
        "approval_gate": "approval_gate",
        "respond": "respond",
    }
    for name in ("hr_agent", "it_agent", "finance_agent", "general_agent"):
        builder.add_conditional_edges(
            name,
            lambda s, _cap=deps.max_tool_iterations: _route_after_specialist_hitl(s, _cap),
            specialist_targets,
        )

    builder.add_conditional_edges(
        "pii_redact_chunks",
        route_after_redact_chunks,
        {"policy_check_pre": "policy_check_pre", "respond": "respond"},
    )
    builder.add_conditional_edges(
        "policy_check_pre",
        route_after_policy_pre,
        {"generate": "generate", "respond": "respond"},
    )
    builder.add_edge("generate", "verify")
    builder.add_conditional_edges(
        "verify",
        lambda s, _cap=deps.max_verification_retries: route_after_verify(s, _cap),
        {"retry": "retry", "policy_check_post": "policy_check_post"},
    )
    builder.add_edge("retry", "generate")
    builder.add_conditional_edges(
        "policy_check_post",
        route_after_policy_post,
        {"pii_detokenize": "pii_detokenize", "respond": "respond"},
    )
    builder.add_edge("pii_detokenize", "approval_gate")
    builder.add_edge("approval_gate", "cache_store")
    builder.add_edge("cache_store", "respond")
    builder.add_edge("respond", END)

    return builder.compile(
        checkpointer=checkpointer if checkpointer is not None else DEFAULT_CHECKPOINTER
    )


def run_atlas_graph(
    initial_state: AtlasState | None,
    deps: GraphDeps,
    *,
    thread_id: str,
    recursion_limit: int = DEFAULT_RECURSION_LIMIT,
    checkpointer: Any = None,
    resume_value: Any = None,
) -> tuple[AtlasState, Any]:
    """Invoke or resume the ATLAS StateGraph and return (state_values, interrupt_payload_or_none)."""
    app_graph = build_atlas_graph(deps, checkpointer=checkpointer)
    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": recursion_limit,
    }
    graph_input: Any = (
        Command(resume=resume_value) if resume_value is not None else initial_state
    )
    result = app_graph.invoke(graph_input, config=config)
    interrupt_payload = result.get("__interrupt__") if isinstance(result, dict) else None
    snapshot = app_graph.get_state(config)
    values: AtlasState = (
        dict(snapshot.values) if snapshot and snapshot.values else dict(result or {})
    )
    return values, interrupt_payload
