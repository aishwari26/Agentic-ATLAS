from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class TierBreakdown(BaseModel):
    tier: str
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: str = "0.000000"
    avg_latency_ms: float = 0.0


class ModelSplitSummary(BaseModel):
    small_requests: int = 0
    large_requests: int = 0
    cache_requests: int = 0
    small_share_pct: float = 0.0
    large_share_pct: float = 0.0
    cache_share_pct: float = 0.0


class DailyCostPoint(BaseModel):
    date: str
    requests: int = 0
    cache_hits: int = 0
    total_cost_usd: str = "0.000000"
    small_cost_usd: str = "0.000000"
    large_cost_usd: str = "0.000000"
    routing_savings_usd: str = "0.000000"
    cache_savings_usd: str = "0.000000"


class TopCachedEntry(BaseModel):
    query_normalized: str
    department: str
    route: str | None = None
    model_tier: str | None = None
    hit_count: int = 0
    created_at: datetime


class CostsSummaryResponse(BaseModel):
    window_days: int
    total_requests: int = 0
    cache_hits: int = 0
    cache_hit_rate_pct: float = 0.0
    total_cost_usd: str = "0.000000"
    llm_cost_usd: str = "0.000000"
    embedding_cost_usd: str = "0.000000"
    judge_cost_usd: str = "0.000000"
    avg_non_cached_request_cost_usd: str = "0.000000"
    routing_savings_usd: str = "0.000000"
    cache_savings_usd: str = "0.000000"
    total_savings_usd: str = "0.000000"
    model_split: ModelSplitSummary
    by_tier: list[TierBreakdown] = Field(default_factory=list)
    daily_trend: list[DailyCostPoint] = Field(default_factory=list)
    top_cached_entries: list[TopCachedEntry] = Field(default_factory=list)
