from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin
from app.db.models import Evaluation, User
from app.schemas.evaluations import (
    EvaluationCaseResponse,
    EvaluationDetailResponse,
    EvaluationDiffResponse,
    EvaluationRunRequest,
    EvaluationSummaryResponse,
)
from app.services.evaluation import (
    build_golden_dataset,
    diff_runs,
    get_evaluation_with_cases,
    list_evaluations,
    run_evaluation,
)

router = APIRouter(prefix="/evaluations", tags=["evaluations"])


def _to_summary(row: Evaluation) -> EvaluationSummaryResponse:
    total = row.total_cases or 0
    pass_rate = round((row.passed_cases / total), 4) if total > 0 else 0.0
    snap = row.config_snapshot or {}
    return EvaluationSummaryResponse(
        id=row.id,
        run_name=row.run_name,
        dataset_name=row.dataset_name,
        status=row.status.value if hasattr(row.status, "value") else str(row.status),
        total_cases=total,
        passed_cases=row.passed_cases,
        pass_rate=pass_rate,
        routing_accuracy=row.routing_accuracy,
        retrieval_recall_at5=row.retrieval_recall_at5,
        citation_accuracy=row.citation_accuracy,
        answer_faithfulness=row.answer_faithfulness,
        task_success_rate=row.task_success_rate,
        approval_correctness=row.approval_correctness,
        injection_block_rate=row.injection_block_rate,
        pii_redaction_recall=row.pii_redaction_recall,
        avg_latency_ms=row.avg_latency_ms,
        p50_latency_ms=snap.get("p50_latency_ms"),
        p95_latency_ms=row.p95_latency_ms,
        avg_cost_usd=row.avg_cost_usd,
        total_cost_usd=row.total_cost_usd,
        config_snapshot=snap,
        created_at=row.created_at,
        completed_at=row.completed_at,
    )


@router.get("", response_model=list[EvaluationSummaryResponse])
def get_evaluations(
    limit: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[EvaluationSummaryResponse]:
    return [_to_summary(r) for r in list_evaluations(db, limit=limit)]


@router.get("/dataset")
def get_dataset_info(_admin: User = Depends(require_admin)) -> dict:
    ds = build_golden_dataset()
    counts: dict[str, int] = {}
    for c in ds:
        counts[c.category.value] = counts.get(c.category.value, 0) + 1
    return {"total_cases": len(ds), "categories": counts}


@router.get("/diff", response_model=EvaluationDiffResponse)
def get_evaluation_diff(
    base: UUID = Query(...),
    target: UUID = Query(...),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> EvaluationDiffResponse:
    base_eval = get_evaluation_with_cases(db, base)
    target_eval = get_evaluation_with_cases(db, target)
    if base_eval is None or target_eval is None:
        raise HTTPException(status_code=404, detail="One or both evaluation runs were not found.")
    return EvaluationDiffResponse(**diff_runs(base_eval, target_eval))


@router.get("/{evaluation_id}", response_model=EvaluationDetailResponse)
def get_evaluation_detail(
    evaluation_id: UUID,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> EvaluationDetailResponse:
    row = get_evaluation_with_cases(db, evaluation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Evaluation run not found.")
    summary = _to_summary(row)
    cases = [
        EvaluationCaseResponse(
            id=c.id,
            evaluation_id=c.evaluation_id,
            case_id=c.case_id,
            category=c.category.value if hasattr(c.category, "value") else str(c.category),
            question=c.question,
            expected_agent=c.expected_agent,
            expected_document=c.expected_document,
            expected_answer_points=list(c.expected_answer_points or []),
            actual_answer=c.actual_answer,
            actual_agent=c.actual_agent,
            actual_citations=list(c.actual_citations or []),
            retrieval_hit=c.retrieval_hit,
            routing_correct=c.routing_correct,
            citation_valid=c.citation_valid,
            faithfulness_score=c.faithfulness_score,
            passed=c.passed,
            judge_notes=c.judge_notes,
            trace_id=c.trace_id,
            latency_ms=c.latency_ms,
            cost_usd=c.cost_usd,
        )
        for c in sorted(row.cases, key=lambda x: x.case_id)
    ]
    return EvaluationDetailResponse(**summary.model_dump(), cases=cases)


@router.post("/run", response_model=EvaluationSummaryResponse)
def trigger_evaluation_run(
    payload: EvaluationRunRequest,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> EvaluationSummaryResponse:
    row = run_evaluation(
        db,
        user_id=admin.id,
        run_name=payload.run_name,
        dataset_name=payload.dataset_name,
        limit=payload.limit,
        categories=payload.categories,
    )
    return _to_summary(row)
