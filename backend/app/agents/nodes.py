import re
from typing import Any

from langgraph.types import interrupt

from app.agents.finance_agent import run_finance_step
from app.agents.hr_agent import run_hr_step
from app.agents.it_agent import run_it_step
from app.agents.rag_agent import CitationRef, GeneralRAGAgent, RAGDraftResult
from app.agents.state import AtlasState, GraphDeps
from app.agents.supervisor import route_query
from app.agents.tools import dict_to_chunk_obj, rewrite_query_with_llm, search_documents_tool
from app.agents.verification_agent import VerificationAgent
from app.prompts.rag_general import load_system_prompt_for_route
from app.services.llm import record_model_call

_GREETING_RE = re.compile(r"^\s*(hi|hello|hey|good\s+(morning|afternoon|evening)|help|\?+)\s*[!.]*\s*$", re.IGNORECASE)
_FOLLOWUP_RE = re.compile(
    r"^\s*(and\b|also\b|what\s+about\b|how\s+about\b|for\b|what\s+if\b|can\s+i\b|does\s+it\b|is\s+it\b|tell\s+me\s+more\b)",
    re.IGNORECASE,
)


def _needs_memory_rewrite(query: str, history: list[dict[str, str]]) -> bool:
    if not history:
        return False
    q = (query or "").strip()
    if len(q.split()) <= 6 or _FOLLOWUP_RE.match(q):
        return True
    return bool(re.search(r"\b(it|that|this|they|them|those|their|same)\b", q.lower()))


def _draft_rank_tuple(
    *, passed: bool, supported: bool, invalid_count: int, confidence: float
) -> list[float]:
    return [float(int(passed)), float(int(supported)), float(-invalid_count), float(confidence)]


def load_memory_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    raw_q = state["query"].strip()
    history = list(state.get("history") or [])
    standalone = raw_q
    rewritten = False
    updates: dict[str, Any] = {}

    if _needs_memory_rewrite(raw_q, history):
        step_obj, t0 = (
            deps.create_step(
                deps.db,
                trace_id=deps.trace_id,
                step_number=deps.next_step_num(),
                step_type="tool_call",
                agent_name="memory",
                input_data={"tool": "rewrite_followup", "history_turns": len(history)},
            )
            if deps.create_step
            else (None, 0.0)
        )
        transcript = "\n".join(
            f"{t.get('role', 'user').upper()}: {(t.get('content') or '')[:300]}"
            for t in history[-6:]
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "Rewrite the follow-up question into a single standalone question using the conversation history. "
                    "Preserve the user's intent and exact policy terms. Return ONLY the standalone question."
                ),
            },
            {
                "role": "user",
                "content": f"CONVERSATION HISTORY:\n{transcript}\n\nFOLLOW-UP QUESTION:\n{raw_q}",
            },
        ]
        try:
            res = deps.small_llm.complete(messages, temperature=0.0, max_tokens=100)
            record_model_call(
                deps.db,
                res,
                trace_id=deps.trace_id,
                trace_step_id=step_obj.id if step_obj else None,
            )
            candidate = (res.content or "").strip().strip('"').strip("'")
            if candidate:
                standalone = candidate
                rewritten = candidate.lower() != raw_q.lower()
            updates.update(deps.add_cost(state, res))
        except Exception:
            standalone = raw_q
        if deps.finish_step and step_obj:
            deps.finish_step(
                step_obj,
                t0,
                status="passed",
                output_data={"standalone_query": standalone, "rewritten": rewritten},
            )

    updates.update(
        {
            "standalone_query": standalone,
            "current_query": standalone,
            "memory_rewritten": rewritten,
            "tool_iterations": 0,
            "pending_tool_action": "",
            "verify_retries": 0,
            "rewrite_history": [],
            "tool_results": [],
            "chunks": [],
            "retrieval_confidence": 0.0,
            "retrieval_found": False,
            "live_data_used": False,
            "direct_response": False,
            "draft_answer": "",
            "draft_citations": [],
            "draft_invalid_citations": [],
            "draft_is_abstention": False,
            "verify_passed": False,
            "verify_supported": False,
            "verify_confidence": 0.0,
            "retry_feedback": "",
            "best_draft": {},
            "best_rank": None,
            "pending_approval": None,
            "approval_decision": None,
            "final_answer": "",
            "final_citations": [],
        }
    )
    return updates


def supervisor_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    q = state.get("standalone_query") or state["query"]
    deps.emit_event({"type": "status", "step": "route", "detail": "Supervisor routing request"})
    step_obj, t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="route",
            agent_name="supervisor",
            input_data={"query": q},
        )
        if deps.create_step
        else (None, 0.0)
    )
    decision = route_query(
        q,
        deps.small_llm,
        db=deps.db,
        trace_id=deps.trace_id,
        trace_step_id=step_obj.id if step_obj else None,
    )
    route_node_map = {
        "hr": "hr_agent",
        "it": "it_agent",
        "finance": "finance_agent",
        "general": "general_agent",
    }
    if deps.finish_step and step_obj:
        deps.finish_step(
            step_obj,
            t0,
            status="passed",
            output_data={
                "route": decision.route,
                "confidence": round(decision.confidence, 4),
                "complexity": decision.complexity,
                "compare_versions": decision.compare_versions,
                "reason": decision.reason,
            },
        )

    updates: dict[str, Any] = {
        "route": decision.route,
        "route_node": route_node_map[decision.route],
        "route_confidence": decision.confidence,
        "complexity": decision.complexity,
        "route_reason": decision.reason,
        "compare_versions": decision.compare_versions,
    }
    updates.update(deps.add_cost(state, decision.llm_result))
    return updates


def general_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    q = state.get("standalone_query") or state["query"]
    if int(state.get("tool_iterations", 0)) == 0 and _GREETING_RE.match(q):
        msg = (
            "I can help with Acme Corp **HR**, **IT**, and **Finance** policies "
            "(for example: leave balances, VPN troubleshooting, expense reimbursement, "
            "or comparing travel policy versions). What would you like to check?"
        )
        return {
            "tool_iterations": 1,
            "direct_response": True,
            "final_answer": msg,
            "final_citations": [],
            "draft_answer": msg,
            "draft_citations": [],
            "verify_passed": True,
            "pending_tool_action": "done",
            "model_tier_used": "small",
        }

    iteration = int(state.get("tool_iterations", 0)) + 1
    query = state.get("current_query") or q
    allowed = tuple(state.get("allowed_access_levels") or ["internal"])
    compare = bool(state.get("compare_versions", False))

    deps.emit_event(
        {"type": "status", "step": "retrieve", "detail": f"General agent searching all docs (pass {iteration}/{deps.max_tool_iterations})"}
    )
    step_obj, t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="retrieve",
            agent_name="general_agent",
            input_data={"query": query, "department": None, "iteration": iteration, "access_levels": list(allowed), "compare_versions": compare},
        )
        if deps.create_step
        else (None, 0.0)
    )
    res = search_documents_tool(
        deps.db,
        query,
        department=None,
        supervisor_confidence=1.0,
        allowed_access_levels=allowed,
        include_all_versions=compare,
        settings=deps.settings,
        embedding_client=deps.embedding_client,
        trace_id=deps.trace_id,
        trace_step_id=step_obj.id if step_obj else None,
    )
    if deps.finish_step and step_obj:
        deps.finish_step(
            step_obj,
            t0,
            status="passed",
            output_data={"found": res["found"], "confidence": round(res["confidence"], 4), "chunks_retrieved": len(res["chunks"])},
        )

    updates: dict[str, Any] = {
        "tool_iterations": iteration,
        "chunks": res["chunks"],
        "retrieval_confidence": res["confidence"],
        "retrieval_found": res["found"],
        "pending_tool_action": "done",
    }
    if not res["found"] and iteration < deps.max_tool_iterations:
        prior = list(state.get("rewrite_history") or [])
        rw_step, rw_t0 = (
            deps.create_step(
                deps.db,
                trace_id=deps.trace_id,
                step_number=deps.next_step_num(),
                step_type="tool_call",
                agent_name="general_agent",
                input_data={"tool": "rewrite_query", "iteration": iteration},
            )
            if deps.create_step
            else (None, 0.0)
        )
        new_q, llm_res = rewrite_query_with_llm(
            deps.small_llm,
            q,
            query,
            iteration=iteration,
            prior_rewrites=prior,
            db=deps.db,
            trace_id=deps.trace_id,
            trace_step_id=rw_step.id if rw_step else None,
        )
        if deps.finish_step and rw_step:
            deps.finish_step(rw_step, rw_t0, status="passed", output_data={"rewritten_query": new_q})
        updates.update(deps.add_cost(state, llm_res))
        updates["current_query"] = new_q
        updates["rewrite_history"] = prior + [new_q]
        updates["pending_tool_action"] = "retry_search"
    return updates


def hr_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    return run_hr_step(state, deps)


def it_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    return run_it_step(state, deps)


def finance_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    return run_finance_step(state, deps)


def generate_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    q = state.get("standalone_query") or state["query"]
    attempt = int(state.get("verify_retries", 0)) + 1
    chunk_objs = [dict_to_chunk_obj(c) for c in (state.get("chunks") or [])]
    retry_fb = state.get("retry_feedback") or None
    active_route = (state.get("route") or "general").strip().lower()
    system_prompt, prompt_source = load_system_prompt_for_route(active_route)

    raw_complexity = state.get("complexity")
    complexity = str(raw_complexity).strip().lower() if raw_complexity is not None else ""
    if complexity == "simple" and deps.small_llm is not None:
        primary_llm = deps.small_llm
        fallback_llm = None
        routing_reason = "supervisor complexity='simple' -> SMALL tier"
    elif complexity == "simple":
        primary_llm = deps.large_llm
        fallback_llm = None
        routing_reason = "supervisor complexity='simple', SMALL unavailable -> LARGE tier"
    else:
        resolved = complexity or "missing"
        primary_llm = deps.large_llm
        fallback_llm = deps.small_llm
        routing_reason = (
            f"supervisor complexity='{resolved}' -> LARGE tier"
            if complexity == "complex"
            else f"supervisor complexity='{resolved}' (default) -> LARGE tier"
        )
    selected_tier = primary_llm.model_tier.value

    deps.emit_event({
        "type": "status",
        "step": "generate",
        "detail": f"Drafting grounded answer on {selected_tier.upper()} ({routing_reason}, attempt {attempt})",
    })
    step_obj, t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="generate",
            agent_name=state.get("route_node", "general_agent"),
            input_data={
                "attempt": attempt,
                "route": active_route,
                "prompt_source": prompt_source,
                "chunks_count": len(chunk_objs),
                "has_retry_feedback": bool(retry_fb),
                "complexity": complexity or "missing",
                "selected_tier": selected_tier,
                "routing_reason": routing_reason,
            },
        )
        if deps.create_step
        else (None, 0.0)
    )
    from app.core.errors import AppError

    used_fallback = False
    fallback_reason: str | None = None
    try:
        rag_agent = GeneralRAGAgent(primary_llm, system_prompt=system_prompt)
        draft = rag_agent.generate_draft(
            q,
            chunk_objs,
            history=list(state.get("history") or []),
            retry_feedback=retry_fb,
            db=deps.db,
            trace_id=deps.trace_id,
            trace_step_id=step_obj.id if step_obj else None,
        )
        used_tier = primary_llm.model_tier.value
    except AppError as exc:
        if (
            exc.code != "LLM_PROVIDER_UNAVAILABLE"
            or fallback_llm is None
            or fallback_llm is primary_llm
        ):
            raise
        used_fallback = True
        fallback_reason = str(exc.message)[:240]
        deps.emit_event({
            "type": "status",
            "step": "generate",
            "detail": f"Primary model unavailable; falling back to {fallback_llm.model_name}",
        })
        rag_agent = GeneralRAGAgent(fallback_llm, system_prompt=system_prompt)
        draft = rag_agent.generate_draft(
            q,
            chunk_objs,
            history=list(state.get("history") or []),
            retry_feedback=retry_fb,
            db=deps.db,
            trace_id=deps.trace_id,
            trace_step_id=step_obj.id if step_obj else None,
        )
        used_tier = fallback_llm.model_tier.value

    if deps.finish_step and step_obj:
        deps.finish_step(
            step_obj,
            t0,
            status="passed",
            output_data={
                "route": active_route,
                "prompt_source": prompt_source,
                "chars": len(draft.answer),
                "is_abstention": draft.is_abstention,
                "citations_count": len(draft.citations),
                "invalid_citations": draft.invalid_citations,
                "complexity": complexity or "missing",
                "selected_tier": selected_tier,
                "used_tier": used_tier,
                "routing_reason": routing_reason,
                "used_fallback_model": used_fallback,
                "fallback_reason": fallback_reason,
                "model_name": draft.llm_result.model_name if draft.llm_result else None,
            },
        )
    updates: dict[str, Any] = {
        "draft_answer": draft.answer,
        "draft_citations": [c.to_dict() for c in draft.citations],
        "draft_invalid_citations": list(draft.invalid_citations),
        "draft_is_abstention": bool(draft.is_abstention),
        "model_tier_used": used_tier,
    }
    updates.update(deps.add_cost(state, draft.llm_result))
    return updates


def verify_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    q = state.get("standalone_query") or state["query"]
    attempt = int(state.get("verify_retries", 0)) + 1
    chunk_objs = [dict_to_chunk_obj(c) for c in (state.get("chunks") or [])]
    citations = [
        CitationRef(
            title=c.get("title", ""),
            section=c.get("section", "General"),
            page=c.get("page"),
            chunk_id=c.get("chunk_id"),
        )
        for c in (state.get("draft_citations") or [])
    ]
    draft = RAGDraftResult(
        answer=state.get("draft_answer", ""),
        citations=citations,
        invalid_citations=list(state.get("draft_invalid_citations") or []),
        is_abstention=bool(state.get("draft_is_abstention", False)),
    )

    deps.emit_event({"type": "status", "step": "verify", "detail": f"Verifying claims and citations (attempt {attempt})"})
    step_obj, t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="verify",
            agent_name="verifier",
            input_data={"attempt": attempt, "citations_count": len(citations)},
        )
        if deps.create_step
        else (None, 0.0)
    )
    verifier = VerificationAgent(deps.small_llm)
    res = verifier.verify(
        q,
        draft,
        chunk_objs,
        db=deps.db,
        trace_id=deps.trace_id,
        trace_step_id=step_obj.id if step_obj else None,
    )
    fb_text = "" if res.passed else res.to_retry_feedback()
    if deps.finish_step and step_obj:
        deps.finish_step(
            step_obj,
            t0,
            status="passed" if res.passed else "failed",
            output_data={
                "supported": res.supported,
                "confidence": round(res.confidence, 4),
                "invalid_citations": res.invalid_citations,
                "missing_citations": res.missing_citations,
                "unsupported_claims": res.unsupported_claims,
            },
            error_message=None if res.passed else fb_text,
        )

    rank = _draft_rank_tuple(
        passed=res.passed,
        supported=res.supported,
        invalid_count=len(res.invalid_citations),
        confidence=res.confidence,
    )
    prev_rank = state.get("best_rank")
    updates: dict[str, Any] = {
        "verify_passed": bool(res.passed),
        "verify_supported": bool(res.supported),
        "verify_confidence": float(res.confidence),
        "retry_feedback": fb_text,
    }
    if prev_rank is None or rank > prev_rank:
        updates["best_rank"] = rank
        updates["best_draft"] = {
            "answer": draft.answer,
            "citations": state.get("draft_citations") or [],
        }
    updates.update(deps.add_cost(state, res.llm_result))
    return updates


def retry_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    retries_used = int(state.get("verify_retries", 0)) + 1
    if deps.create_step and deps.finish_step:
        step_obj, t0 = deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="retry",
            agent_name="verifier",
            input_data={"attempt": retries_used, "max_retries": deps.max_verification_retries},
        )
        deps.finish_step(
            step_obj,
            t0,
            status="passed",
            output_data={"feedback": state.get("retry_feedback", "")},
        )
    return {"verify_retries": retries_used}


def approval_gate_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    """Phase 7 hook: pauses cleanly via LangGraph interrupt() whenever an approval payload is set."""
    pending = state.get("pending_approval")
    if not pending:
        return {}
    if deps.create_step and deps.finish_step:
        step_obj, t0 = deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="approval",
            agent_name="approval_gate",
            input_data=pending,
        )
        deps.finish_step(
            step_obj,
            t0,
            status="needs_approval",
            output_data={"status": "interrupted"},
        )
    decision = interrupt(pending)
    return {"approval_decision": decision, "pending_approval": None}


def respond_node(state: AtlasState, _deps: GraphDeps) -> dict[str, Any]:
    if state.get("direct_response"):
        return {
            "final_answer": state.get("final_answer") or state.get("draft_answer", ""),
            "final_citations": list(state.get("final_citations") or []),
        }
    best = state.get("best_draft") or {}
    return {
        "final_answer": best.get("answer") or state.get("draft_answer", ""),
        "final_citations": list(best.get("citations") or state.get("draft_citations") or []),
    }


def route_from_supervisor(state: AtlasState) -> str:
    return state.get("route_node", "general_agent")


def route_after_specialist(state: AtlasState, max_iterations: int) -> str:
    if state.get("direct_response"):
        return "policy_check_post"
    if (
        state.get("pending_tool_action") == "retry_search"
        and int(state.get("tool_iterations", 0)) < max_iterations
    ):
        return state.get("route_node", "general_agent")
    return "pii_redact_chunks"


def route_after_verify(state: AtlasState, max_retries: int) -> str:
    if state.get("verify_passed"):
        return "policy_check_post"
    if int(state.get("verify_retries", 0)) < max_retries:
        return "retry"
    return "policy_check_post"


# ---------------------------------------------------------------------------
# Phase 6 Security & Governance Guardrail Nodes
# ---------------------------------------------------------------------------
from app.services.injection import check_user_input, filter_chunks
from app.services.pii import (
    PIITokenizer,
    mask_residual_tokens,
    parse_known_names,
    summarize_matches,
)
from app.services.policy_engine import (
    check_residual_pii_tokens,
    evaluate_post_verify,
    evaluate_pre_generation,
    first_failure,
)
from app.services.security_events import (
    log_injection_record,
    log_pii_findings,
    log_security_event,
)

_SAFE_INJECTION_REFUSAL = (
    "I cannot fulfill this request because it contains instructions that attempt to "
    "override system or security policies."
)
_SAFE_INDIRECT_REFUSAL = (
    "I could not answer using the retrieved documents because potentially unsafe "
    "instructions were detected and blocked."
)


def injection_check_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    raw_q = (state.get("query") or "").strip()
    threshold = str(getattr(deps.settings, "INJECTION_BLOCK_SEVERITY", "high"))
    use_judge = bool(getattr(deps.settings, "INJECTION_USE_LLM_CLASSIFIER", False))

    step_obj, t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="injection_check",
            agent_name="injection_guard",
            input_data={"source": "user_input", "query_length": len(raw_q)},
        )
        if deps.create_step
        else (None, 0.0)
    )
    res = check_user_input(
        raw_q,
        block_severity=threshold,
        use_llm_classifier=use_judge,
        small_llm=deps.small_llm,
    )
    events: list[dict[str, Any]] = []
    if res.rule_id:
        log_injection_record(deps.db, res, trace_id=deps.trace_id)
        events.append(
            log_security_event(
                deps.db,
                event_type="injection",
                severity=res.severity or "high",
                route="blocked" if res.blocked else state.get("route"),
                rule_id=res.rule_id,
                detector=res.detector,
                action_taken="blocked" if res.blocked else "flagged",
                detail=res.reason,
                trace_id=deps.trace_id,
            )
        )
    if deps.finish_step and step_obj:
        deps.finish_step(
            step_obj,
            t0,
            status="failed" if res.blocked else "passed",
            output_data=res.to_dict(),
            error_message=res.reason if res.blocked else None,
        )

    updates: dict[str, Any] = {
        "security_blocked": bool(res.blocked),
        "security_block_reason": res.reason if res.blocked else "",
        "security_events": events,
        "injection_blocked_chunks": 0,
        "policy_results": [],
        "policy_flagged": False,
        "pii_tokens_count": 0,
    }
    if res.blocked:
        updates.update(
            {
                "route": "blocked",
                "route_node": "blocked",
                "direct_response": True,
                "final_answer": _SAFE_INJECTION_REFUSAL,
                "final_citations": [],
                "best_draft": {},
                "best_rank": None,
                "draft_answer": _SAFE_INJECTION_REFUSAL,
                "draft_citations": [],
            }
        )
    return updates


def pii_tokenize_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    deps.pii_token_map.clear()
    mode = str(getattr(deps.settings, "REDACTION_MODE", "tokenize"))
    known_names = parse_known_names(getattr(deps.settings, "PII_KNOWN_NAMES", ""))
    tokenizer = PIITokenizer(mode=mode, known_names=known_names, token_map=deps.pii_token_map)  # type: ignore[arg-type]

    step_obj, t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="pii_scan",
            agent_name="pii_guard",
            input_data={"stage": "input", "redaction_mode": mode},
        )
        if deps.create_step
        else (None, 0.0)
    )

    raw_q = state.get("query") or ""
    tok_q, q_matches = tokenizer.tokenize_text(raw_q)

    new_history: list[dict[str, str]] = []
    hist_matches_total = 0
    for turn in (state.get("history") or []):
        t_content = str(turn.get("content") or "")
        tok_t, t_matches = tokenizer.tokenize_text(t_content)
        hist_matches_total += len(t_matches)
        new_history.append({**turn, "content": tok_t})

    counts = summarize_matches(q_matches)
    events = list(state.get("security_events") or [])
    if q_matches:
        log_pii_findings(deps.db, q_matches, source_type="query", source_id=deps.trace_id)
        detail = f"Redacted {len(q_matches)} input PII span(s): " + ", ".join(
            f"{k}={v}" for k, v in counts.items()
        )
        events.append(
            log_security_event(
                deps.db,
                event_type="pii",
                severity="low",
                route=state.get("route"),
                rule_id=f"PII-{mode.upper()}",
                detector="regex",
                action_taken="sanitized",
                detail=detail,
                trace_id=deps.trace_id,
            )
        )

    if deps.finish_step and step_obj:
        deps.finish_step(
            step_obj,
            t0,
            status="passed",
            output_data={
                "redaction_mode": mode,
                "query_entities": counts,
                "query_redactions": len(q_matches),
                "history_redactions": hist_matches_total,
            },
        )

    return {
        "query": tok_q,
        "standalone_query": tok_q,
        "current_query": tok_q,
        "history": new_history,
        "pii_tokens_count": len(q_matches) + hist_matches_total,
        "security_events": events,
    }


def pii_redact_chunks_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    raw_chunks = list(state.get("chunks") or [])
    threshold = str(getattr(deps.settings, "INJECTION_BLOCK_SEVERITY", "high"))
    use_judge = bool(getattr(deps.settings, "INJECTION_USE_LLM_CLASSIFIER", False))
    mode = str(getattr(deps.settings, "REDACTION_MODE", "tokenize"))
    known_names = parse_known_names(getattr(deps.settings, "PII_KNOWN_NAMES", ""))

    # 1) Indirect injection check on retrieved chunks BEFORE any LLM sees them
    inj_step, inj_t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="injection_check",
            agent_name="injection_guard",
            input_data={"source": "retrieved_document", "chunks_in": len(raw_chunks)},
        )
        if deps.create_step
        else (None, 0.0)
    )
    clean_chunks, blocked_chunks = filter_chunks(
        raw_chunks,
        block_severity=threshold,
        use_llm_classifier=use_judge,
        small_llm=deps.small_llm,
    )
    events = list(state.get("security_events") or [])
    for ch, res in blocked_chunks:
        log_injection_record(
            deps.db,
            res,
            trace_id=deps.trace_id,
            document_id=ch.get("document_id"),
        )
        events.append(
            log_security_event(
                deps.db,
                event_type="injection",
                severity=res.severity or "high",
                route=state.get("route"),
                rule_id=res.rule_id,
                detector=res.detector,
                action_taken="blocked",
                detail=f"{res.reason} (chunk dropped)",
                trace_id=deps.trace_id,
            )
        )
    all_poisoned = bool(raw_chunks) and not clean_chunks and bool(blocked_chunks)
    if deps.finish_step and inj_step:
        deps.finish_step(
            inj_step,
            inj_t0,
            status="failed" if blocked_chunks else "passed",
            output_data={
                "chunks_in": len(raw_chunks),
                "chunks_clean": len(clean_chunks),
                "chunks_blocked": len(blocked_chunks),
                "all_poisoned": all_poisoned,
            },
            error_message="All retrieved chunks blocked for indirect injection" if all_poisoned else None,
        )

    if all_poisoned:
        return {
            "chunks": [],
            "injection_blocked_chunks": len(blocked_chunks),
            "security_blocked": True,
            "security_block_reason": "Indirect injection detected in all retrieved documents",
            "security_events": events,
            "route": "blocked",
            "route_node": "blocked",
            "direct_response": True,
            "final_answer": _SAFE_INDIRECT_REFUSAL,
            "final_citations": [],
            "best_draft": {},
            "best_rank": None,
            "draft_answer": _SAFE_INDIRECT_REFUSAL,
            "draft_citations": [],
        }

    # 2) PII redaction on clean retrieved chunks
    pii_step, pii_t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="pii_scan",
            agent_name="pii_guard",
            input_data={"stage": "chunks", "chunks_in": len(clean_chunks), "redaction_mode": mode},
        )
        if deps.create_step
        else (None, 0.0)
    )
    tokenizer = PIITokenizer(mode=mode, known_names=known_names, token_map=deps.pii_token_map)  # type: ignore[arg-type]
    redacted_chunks, per_chunk = tokenizer.redact_chunks(clean_chunks)
    all_chunk_matches = []
    for ch, matches in per_chunk:
        all_chunk_matches.extend(matches)
        log_pii_findings(
            deps.db,
            matches,
            source_type="chunk",
            source_id=ch.get("chunk_id") or ch.get("id"),
            document_id=ch.get("document_id"),
        )
    chunk_counts = summarize_matches(all_chunk_matches)
    if all_chunk_matches:
        detail = f"Redacted {len(all_chunk_matches)} chunk PII span(s): " + ", ".join(
            f"{k}={v}" for k, v in chunk_counts.items()
        )
        events.append(
            log_security_event(
                deps.db,
                event_type="pii",
                severity="low",
                route=state.get("route"),
                rule_id=f"PII-CHUNK-{mode.upper()}",
                detector="regex",
                action_taken="sanitized",
                detail=detail,
                trace_id=deps.trace_id,
            )
        )
    if deps.finish_step and pii_step:
        deps.finish_step(
            pii_step,
            pii_t0,
            status="passed",
            output_data={
                "chunks_out": len(redacted_chunks),
                "chunk_entities": chunk_counts,
                "chunk_redactions": len(all_chunk_matches),
            },
        )

    return {
        "chunks": redacted_chunks,
        "injection_blocked_chunks": len(blocked_chunks),
        "pii_tokens_count": int(state.get("pii_tokens_count", 0)) + len(all_chunk_matches),
        "security_events": events,
    }


def policy_check_pre_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    query = state.get("standalone_query") or state.get("query") or ""
    role = state.get("user_role") or deps.user_role
    chunks = list(state.get("chunks") or [])
    pending = state.get("pending_approval")

    step_obj, t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="tool_call",
            agent_name="policy_engine",
            tool_name="policy_engine_pre",
            input_data={"stage": "pre_generate", "user_role": role, "chunks_count": len(chunks)},
        )
        if deps.create_step
        else (None, 0.0)
    )
    results = evaluate_pre_generation(query, role, chunks=chunks, pending_approval=pending)
    failed = first_failure(results)
    events = list(state.get("security_events") or [])
    if failed is not None:
        events.append(
            log_security_event(
                deps.db,
                event_type=failed.event_type,
                severity=failed.severity,
                route="blocked",
                rule_id=failed.rule_id,
                detector="policy_engine",
                action_taken="blocked",
                detail=failed.reason,
                trace_id=deps.trace_id,
            )
        )
    if deps.finish_step and step_obj:
        deps.finish_step(
            step_obj,
            t0,
            status="failed" if failed else "passed",
            output_data={"rules": [r.to_dict() for r in results]},
            error_message=failed.reason if failed else None,
        )

    updates: dict[str, Any] = {
        "policy_results": [r.to_dict() for r in results],
        "security_events": events,
    }
    if failed is not None:
        updates.update(
            {
                "security_blocked": True,
                "security_block_reason": failed.reason,
                "route": "blocked",
                "route_node": "blocked",
                "direct_response": True,
                "final_answer": failed.reason,
                "final_citations": [],
                "best_draft": {},
                "best_rank": None,
                "draft_answer": failed.reason,
                "draft_citations": [],
            }
        )
    return updates


def policy_check_post_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    if state.get("security_blocked"):
        return {}
    query = state.get("standalone_query") or state.get("query") or ""
    role = state.get("user_role") or deps.user_role
    chunks = list(state.get("chunks") or [])
    pending = state.get("pending_approval")
    # Post-verify runs before detokenize, so pass "" for POL-04 here; POL-04 executes right after detokenize.
    step_obj, t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="tool_call",
            agent_name="policy_engine",
            tool_name="policy_engine_post",
            input_data={"stage": "post_verify", "user_role": role},
        )
        if deps.create_step
        else (None, 0.0)
    )
    results = evaluate_post_verify(query, "", role, chunks=chunks, pending_approval=pending)
    failed = first_failure(results)
    events = list(state.get("security_events") or [])
    if failed is not None:
        events.append(
            log_security_event(
                deps.db,
                event_type=failed.event_type,
                severity=failed.severity,
                route="blocked",
                rule_id=failed.rule_id,
                detector="policy_engine",
                action_taken="blocked",
                detail=failed.reason,
                trace_id=deps.trace_id,
            )
        )
    if deps.finish_step and step_obj:
        deps.finish_step(
            step_obj,
            t0,
            status="failed" if failed else "passed",
            output_data={"rules": [r.to_dict() for r in results]},
            error_message=failed.reason if failed else None,
        )

    updates: dict[str, Any] = {
        "policy_results": [r.to_dict() for r in results],
        "security_events": events,
    }
    if failed is not None:
        updates.update(
            {
                "security_blocked": True,
                "security_block_reason": failed.reason,
                "route": "blocked",
                "route_node": "blocked",
                "direct_response": True,
                "final_answer": failed.reason,
                "final_citations": [],
                "best_draft": {},
                "best_rank": None,
                "draft_answer": failed.reason,
                "draft_citations": [],
            }
        )
    return updates


def pii_detokenize_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    if state.get("security_blocked"):
        return {}
    mode = str(getattr(deps.settings, "REDACTION_MODE", "tokenize"))
    tokenizer = PIITokenizer(mode=mode, token_map=deps.pii_token_map)  # type: ignore[arg-type]

    step_obj, t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="pii_scan",
            agent_name="pii_guard",
            input_data={"stage": "detokenize", "redaction_mode": mode},
        )
        if deps.create_step
        else (None, 0.0)
    )

    draft_ans = tokenizer.detokenize_text(state.get("draft_answer") or "")
    best = dict(state.get("best_draft") or {})
    if best.get("answer"):
        best["answer"] = tokenizer.detokenize_text(str(best["answer"]))
    final_ans = tokenizer.detokenize_text(state.get("final_answer") or "")

    # Check active outbound answer for residual un-detokenized PII tokens (POL-04)
    active_out = final_ans if state.get("direct_response") else (best.get("answer") or draft_ans)
    pol04 = check_residual_pii_tokens(active_out)
    flagged = not pol04.passed
    events = list(state.get("security_events") or [])
    policy_results = list(state.get("policy_results") or [])
    policy_results = [r for r in policy_results if r.get("rule_id") != "POL-04"]
    policy_results.append(pol04.to_dict())

    if flagged:
        draft_ans = mask_residual_tokens(draft_ans)
        if best.get("answer"):
            best["answer"] = mask_residual_tokens(str(best["answer"]))
        if final_ans:
            final_ans = mask_residual_tokens(final_ans)
        events.append(
            log_security_event(
                deps.db,
                event_type="policy",
                severity=pol04.severity,
                route=state.get("route"),
                rule_id=pol04.rule_id,
                detector="policy_engine",
                action_taken="flagged",
                detail=pol04.reason,
                trace_id=deps.trace_id,
            )
        )

    if deps.finish_step and step_obj:
        deps.finish_step(
            step_obj,
            t0,
            status="failed" if flagged else "passed",
            output_data={
                "detokenized_keys_count": len(deps.pii_token_map),
                "pol_04": pol04.to_dict(),
                "flagged_residual_tokens": flagged,
            },
            error_message=pol04.reason if flagged else None,
        )

    updates: dict[str, Any] = {
        "draft_answer": draft_ans,
        "best_draft": best,
        "final_answer": final_ans,
        "policy_results": policy_results,
        "policy_flagged": flagged,
        "security_events": events,
    }
    return updates


def route_after_injection(state: AtlasState) -> str:
    return "respond" if state.get("security_blocked") else "pii_tokenize"


def route_after_redact_chunks(state: AtlasState) -> str:
    return "respond" if state.get("security_blocked") else "policy_check_pre"


def route_after_policy_pre(state: AtlasState) -> str:
    return "respond" if state.get("security_blocked") else "generate"


def route_after_policy_post(state: AtlasState) -> str:
    return "respond" if state.get("security_blocked") else "pii_detokenize"


def cache_lookup_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    import logging
    from sqlalchemy import update
    from app.db.models import Trace
    from app.services.cache import lookup_cache, normalize_query
    from app.services.retrieval import access_levels_for_role, is_version_comparison_query

    if not getattr(deps.settings, "CACHE_ENABLED", False):
        return {"cache_hit": False, "cache_reason": "disabled"}
    if state.get("security_blocked") or state.get("direct_response") or state.get("policy_flagged"):
        return {"cache_hit": False, "cache_reason": "security_skip"}
    if int(state.get("pii_tokens_count") or 0) > 0 or bool(deps.pii_token_map):
        return {"cache_hit": False, "cache_reason": "pii_present"}
    query = str(state.get("standalone_query") or state.get("current_query") or state.get("query") or "").strip()
    if not query:
        return {"cache_hit": False, "cache_reason": "empty_query"}
    if state.get("compare_versions") or is_version_comparison_query(query):
        return {"cache_hit": False, "cache_reason": "version_comparison"}
    allowed = state.get("allowed_access_levels")
    if allowed is None:
        allowed = access_levels_for_role(state.get("user_role") or deps.user_role)
    step_obj, t0 = (
        deps.create_step(
            deps.db, trace_id=deps.trace_id, step_number=deps.next_step_num(),
            step_type="cache_lookup", agent_name="cache", input_data={"query_len": len(query)},
        ) if deps.create_step else (None, 0.0)
    )
    res = lookup_cache(
        deps.db, query, allowed_access_levels=allowed, settings=deps.settings,
        embedding_client=deps.embedding_client, trace_id=deps.trace_id,
        trace_step_id=getattr(step_obj, "id", None), embed_on_miss=False,
    )
    deps.cache_query_norm = res.query_norm or normalize_query(query)
    deps.cache_query_embedding = res.query_embedding
    deps.cache_access_scope = tuple(allowed)
    if deps.finish_step and step_obj is not None:
        deps.finish_step(
            step_obj, t0, status="passed",
            output_data={"hit": res.hit, "layer": res.layer, "reason": res.reason, "similarity": res.similarity, "department": res.department, "llm_cost_usd": "0.000000" if res.hit else None, "cost_saved": res.hit},
        )
    if not res.hit:
        return {"cache_hit": False, "cache_layer": "", "cache_key": "", "cache_similarity": 0.0, "cache_department": "", "cache_reason": res.reason}
    try:
        deps.db.execute(update(Trace).where(Trace.id == deps.trace_id).values(cache_hit=True))
        deps.db.flush()
    except Exception as exc:
        logging.getLogger(__name__).warning("Trace cache_hit update skipped: %s", exc)
    dept = res.route or res.department or "general"
    return {
        "cache_hit": True, "cache_layer": res.layer or "", "cache_key": res.cache_key or "",
        "cache_similarity": float(res.similarity), "cache_department": dept, "cache_reason": res.reason,
        "direct_response": True, "final_answer": res.answer or "", "final_citations": list(res.citations or []),
        "route": dept, "route_node": f"{dept}_agent", "model_tier_used": "cache",
        "total_prompt_tokens": 0, "total_completion_tokens": 0, "total_cost_usd": "0.000000",
    }


def cache_store_node(state: AtlasState, deps: GraphDeps) -> dict[str, Any]:
    from app.services.cache import extract_document_versions, normalize_department, store_cache_entry
    from app.services.retrieval import access_levels_for_role, is_version_comparison_query

    if not getattr(deps.settings, "CACHE_ENABLED", False):
        return {}
    if state.get("cache_hit") or state.get("security_blocked") or state.get("policy_flagged") or state.get("direct_response") or state.get("pending_approval") or state.get("approval_decision") or state.get("live_data_used") or state.get("compare_versions"):
        return {}
    if int(state.get("pii_tokens_count") or 0) > 0 or bool(deps.pii_token_map) or int(state.get("injection_blocked_chunks") or 0) > 0:
        return {}
    if state.get("draft_is_abstention") or not state.get("verify_passed") or not state.get("retrieval_found"):
        return {}
    query = str(deps.cache_query_norm or state.get("standalone_query") or state.get("current_query") or state.get("query") or "").strip()
    if not query or is_version_comparison_query(query):
        return {}
    best = state.get("best_draft") or {}
    answer = str(best.get("answer") or state.get("draft_answer") or "").strip()
    citations = list(best.get("citations") or state.get("draft_citations") or [])
    if not answer or not citations or "could not find enough information" in answer.lower():
        return {}
    doc_versions = extract_document_versions(state.get("chunks") or [])
    if not doc_versions:
        return {}
    allowed = state.get("allowed_access_levels")
    if allowed is None:
        allowed = access_levels_for_role(state.get("user_role") or deps.user_role)
    dept = normalize_department(state.get("route") or state.get("route_node") or "general")
    model_tier = str(state.get("model_tier_used") or "").strip().lower() or None
    model_used = model_tier or deps.settings.LARGE_MODEL_NAME or "unknown"
    ck = store_cache_entry(
        deps.db, query=query, department=dept, route=dept, model_tier=model_tier,
        answer=answer, citations=citations, model_used=model_used,
        document_versions=doc_versions, allowed_access_levels=allowed, settings=deps.settings,
        query_embedding=deps.cache_query_embedding, embedding_client=deps.embedding_client,
        trace_id=deps.trace_id, commit=False,
    )
    return {"cache_key": ck or "", "cache_department": dept} if ck else {}


def route_after_cache_lookup(state: AtlasState) -> str:
    return "respond" if state.get("cache_hit") else "supervisor"
