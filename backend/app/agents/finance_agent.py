from app.agents.state import AtlasState, GraphDeps
from app.agents.tools import (
    check_reimbursement_status_tool,
    rewrite_query_with_llm,
    search_documents_tool,
    wants_reimbursement_status,
)


def run_finance_step(state: AtlasState, deps: GraphDeps) -> dict:
    iteration = int(state.get("tool_iterations", 0)) + 1
    orig_q = state.get("standalone_query") or state["query"]
    query = state.get("current_query") or orig_q
    allowed = tuple(state.get("allowed_access_levels") or ["internal"])
    compare = bool(state.get("compare_versions", False))
    search_dept = "finance" if iteration <= 2 else None
    sup_conf = float(state.get("route_confidence", 0.8)) if search_dept else 0.5
    live_chunks: list[dict] = list(state.get("tool_results") or [])
    live_used = bool(state.get("live_data_used", False))

    if iteration == 1 and wants_reimbursement_status(orig_q):
        cl_step, cl_t0 = (
            deps.create_step(
                deps.db,
                trace_id=deps.trace_id,
                step_number=deps.next_step_num(),
                step_type="tool_call",
                agent_name="finance_agent",
                input_data={"tool": "check_reimbursement_status", "query": orig_q},
            )
            if deps.create_step
            else (None, 0.0)
        )
        claim_items = check_reimbursement_status_tool(
            deps.db, orig_q, user_id=deps.user_id, user_role=deps.user_role
        )
        live_chunks.extend(claim_items)
        live_used = live_used or bool(claim_items)
        if deps.finish_step and cl_step:
            deps.finish_step(cl_step, cl_t0, status="passed", output_data={"claims_found": len(claim_items)})

    deps.emit_event({"type": "status", "step": "retrieve", "detail": f"Finance agent searching (pass {iteration}/{deps.max_tool_iterations})"})
    step_obj, t0 = (
        deps.create_step(
            deps.db,
            trace_id=deps.trace_id,
            step_number=deps.next_step_num(),
            step_type="retrieve",
            agent_name="finance_agent",
            input_data={"query": query, "department": search_dept, "iteration": iteration, "access_levels": list(allowed), "compare_versions": compare},
        )
        if deps.create_step
        else (None, 0.0)
    )
    res = search_documents_tool(
        deps.db,
        query,
        department=search_dept,
        supervisor_confidence=sup_conf,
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

    merged_chunks = live_chunks + res["chunks"] if live_chunks else res["chunks"]
    found_any = bool(res["found"] or live_used)
    updates: dict = {
        "tool_iterations": iteration,
        "chunks": merged_chunks,
        "tool_results": live_chunks,
        "live_data_used": live_used,
        "retrieval_confidence": 1.0 if live_used and not res["found"] else res["confidence"],
        "retrieval_found": found_any,
        "pending_tool_action": "done",
    }
    if not found_any and iteration < deps.max_tool_iterations:
        prior = list(state.get("rewrite_history") or [])
        rw_step, rw_t0 = (
            deps.create_step(
                deps.db,
                trace_id=deps.trace_id,
                step_number=deps.next_step_num(),
                step_type="tool_call",
                agent_name="finance_agent",
                input_data={"tool": "rewrite_query", "iteration": iteration},
            )
            if deps.create_step
            else (None, 0.0)
        )
        new_q, llm_res = rewrite_query_with_llm(
            deps.small_llm,
            orig_q,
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
