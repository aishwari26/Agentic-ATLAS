from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class EvaluationRunRequest(BaseModel):
    run_name: str = Field(default="eval-run", min_length=1, max_length=200)
    dataset_name: str = Field(default="atlas-golden-180", min_length=1, max_length=100)
    limit: int | None = Field(default=None, ge=1, le=180)
    categories: list[str] | None = Field(default=None)


class EvaluationSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_name: str
    dataset_name: str
    status: str
    total_cases: int
    passed_cases: int
    pass_rate: float = 0.0
    routing_accuracy: float | None = None
    retrieval_recall_at5: float | None = None
    citation_accuracy: float | None = None
    answer_faithfulness: float | None = None
    task_success_rate: float | None = None
    approval_correctness: float | None = None
    injection_block_rate: float | None = None
    pii_redaction_recall: float | None = None
    avg_latency_ms: float | None = None
    p50_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    avg_cost_usd: Decimal | None = None
    total_cost_usd: Decimal | None = None
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    completed_at: datetime | None = None


class EvaluationCaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    evaluation_id: UUID
    case_id: str
    category: str
    question: str
    expected_agent: str | None = None
    expected_document: str | None = None
    expected_answer_points: list[str] = Field(default_factory=list)
    actual_answer: str | None = None
    actual_agent: str | None = None
    actual_citations: list[dict[str, Any]] = Field(default_factory=list)
    retrieval_hit: bool | None = None
    routing_correct: bool | None = None
    citation_valid: bool | None = None
    faithfulness_score: float | None = None
    passed: bool
    judge_notes: str | None = None
    trace_id: UUID | None = None
    latency_ms: int | None = None
    cost_usd: Decimal | None = None


class EvaluationDetailResponse(EvaluationSummaryResponse):
    cases: list[EvaluationCaseResponse] = Field(default_factory=list)


class CaseDiffEntry(BaseModel):
    case_id: str
    category: str
    question: str
    base_passed: bool
    target_passed: bool
    base_agent: str | None = None
    target_agent: str | None = None
    base_faithfulness: float | None = None
    target_faithfulness: float | None = None
    base_notes: str | None = None
    target_notes: str | None = None


class MetricDelta(BaseModel):
    base: float | None = None
    target: float | None = None
    delta: float | None = None


class EvaluationDiffResponse(BaseModel):
    base_run_id: UUID
    target_run_id: UUID
    base_run_name: str
    target_run_name: str
    newly_failed: list[CaseDiffEntry] = Field(default_factory=list)
    newly_fixed: list[CaseDiffEntry] = Field(default_factory=list)
    still_failing_count: int = 0
    still_passing_count: int = 0
    metric_deltas: dict[str, MetricDelta] = Field(default_factory=dict)
