from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import CacheEntry, ModelCall, ModelCallTier, Trace
from app.schemas.costs import (
    CostsSummaryResponse,
    DailyCostPoint,
    ModelSplitSummary,
    TierBreakdown,
    TopCachedEntry,
)

_QUANT = Decimal("0.000001")
_ZERO = Decimal("0.000000")
_THOUSAND = Decimal("1000")


def _q(val: Decimal) -> Decimal:
    return val.quantize(_QUANT, rounding=ROUND_HALF_UP)


def _fmt(val: Decimal) -> str:
    return f"{_q(val):.6f}"


def _tier_str(val: Any) -> str:
    return (val.value if hasattr(val, "value") else str(val or "")).strip().lower()


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def calculate_token_cost_usd(
    prompt_tokens: int,
    completion_tokens: int,
    *,
    input_rate_per_1k: float | Decimal,
    output_rate_per_1k: float | Decimal,
) -> Decimal:
    p_tok = Decimal(max(int(prompt_tokens or 0), 0))
    c_tok = Decimal(max(int(completion_tokens or 0), 0))
    in_cost = (p_tok / _THOUSAND) * Decimal(str(input_rate_per_1k))
    out_cost = (c_tok / _THOUSAND) * Decimal(str(output_rate_per_1k))
    return _q(in_cost + out_cost)


def calculate_hypothetical_large_cost(
    prompt_tokens: int,
    completion_tokens: int,
    settings: Settings,
) -> Decimal:
    return calculate_token_cost_usd(
        prompt_tokens,
        completion_tokens,
        input_rate_per_1k=settings.PRICE_LARGE_PER_1K_INPUT,
        output_rate_per_1k=settings.PRICE_LARGE_PER_1K_OUTPUT,
    )


def calculate_routing_savings_usd(
    small_prompt_tokens: int,
    small_completion_tokens: int,
    actual_cost_usd: Decimal,
    settings: Settings,
) -> Decimal:
    hyp_large = calculate_hypothetical_large_cost(
        small_prompt_tokens, small_completion_tokens, settings
    )
    diff = hyp_large - _q(Decimal(str(actual_cost_usd or 0)))
    return _q(diff) if diff > _ZERO else _ZERO


def calculate_cache_savings_usd(cache_hits: int, avg_non_cached_cost_usd: Decimal) -> Decimal:
    if cache_hits <= 0 or avg_non_cached_cost_usd <= _ZERO:
        return _ZERO
    return _q(Decimal(int(cache_hits)) * _q(avg_non_cached_cost_usd))


def get_costs_summary(
    db: Session,
    settings: Settings,
    *,
    days: int = 30,
) -> CostsSummaryResponse:
    """Read-only rollup over existing traces, model_calls, and cache_entries."""
    window_days = max(1, min(int(days), 365))
    now_utc = datetime.now(timezone.utc)
    start_day = (now_utc - timedelta(days=window_days - 1)).date()
    cutoff = datetime(start_day.year, start_day.month, start_day.day, tzinfo=timezone.utc)

    traces = list(db.scalars(select(Trace).where(Trace.created_at >= cutoff)).all())
    calls = list(db.scalars(select(ModelCall).where(ModelCall.created_at >= cutoff)).all())
    top_cached = list(
        db.scalars(
            select(CacheEntry)
            .order_by(CacheEntry.hit_count.desc(), CacheEntry.created_at.desc())
            .limit(10)
        ).all()
    )

    total_requests = len(traces)
    cache_hits = 0
    small_reqs = 0
    large_reqs = 0
    cache_reqs = 0
    non_cached_trace_ids: set[Any] = set()

    daily_requests: dict[str, int] = defaultdict(int)
    daily_cache_hits: dict[str, int] = defaultdict(int)
    daily_total_cost: dict[str, Decimal] = defaultdict(lambda: _ZERO)
    daily_small_cost: dict[str, Decimal] = defaultdict(lambda: _ZERO)
    daily_large_cost: dict[str, Decimal] = defaultdict(lambda: _ZERO)
    daily_routing_savings: dict[str, Decimal] = defaultdict(lambda: _ZERO)

    for tr in traces:
        day_key = _as_utc(tr.created_at).date().isoformat()
        daily_requests[day_key] += 1
        tier = _tier_str(tr.model_tier_used)
        if bool(tr.cache_hit) or tier == "cache":
            cache_hits += 1
            cache_reqs += 1
            daily_cache_hits[day_key] += 1
        else:
            non_cached_trace_ids.add(tr.id)
            if tier == ModelCallTier.SMALL.value:
                small_reqs += 1
            elif tier == ModelCallTier.LARGE.value:
                large_reqs += 1

    tier_stats: dict[str, dict[str, Any]] = {
        t.value: {
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cost_usd": _ZERO,
            "latency_sum": 0,
        }
        for t in (ModelCallTier.SMALL, ModelCallTier.LARGE, ModelCallTier.EMBEDDING, ModelCallTier.JUDGE)
    }

    total_cost = _ZERO
    llm_cost = _ZERO
    embedding_cost = _ZERO
    judge_cost = _ZERO
    routing_savings = _ZERO
    non_cached_llm_cost = _ZERO

    for call in calls:
        day_key = _as_utc(call.created_at).date().isoformat()
        tier = _tier_str(call.model_tier)
        cost = _q(Decimal(str(call.cost_usd or 0)))
        p_tok = int(call.prompt_tokens or 0)
        c_tok = int(call.completion_tokens or 0)
        lat = int(call.latency_ms or 0)

        total_cost += cost
        daily_total_cost[day_key] += cost

        if tier not in tier_stats:
            tier_stats[tier] = {
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cost_usd": _ZERO,
                "latency_sum": 0,
            }
        bucket = tier_stats[tier]
        bucket["calls"] += 1
        bucket["prompt_tokens"] += p_tok
        bucket["completion_tokens"] += c_tok
        bucket["cost_usd"] += cost
        bucket["latency_sum"] += lat

        if tier == ModelCallTier.SMALL.value:
            llm_cost += cost
            daily_small_cost[day_key] += cost
            saved = calculate_routing_savings_usd(p_tok, c_tok, cost, settings)
            routing_savings += saved
            daily_routing_savings[day_key] += saved
            if call.trace_id in non_cached_trace_ids:
                non_cached_llm_cost += cost
        elif tier == ModelCallTier.LARGE.value:
            llm_cost += cost
            daily_large_cost[day_key] += cost
            if call.trace_id in non_cached_trace_ids:
                non_cached_llm_cost += cost
        elif tier == ModelCallTier.EMBEDDING.value:
            embedding_cost += cost
        elif tier == ModelCallTier.JUDGE.value:
            judge_cost += cost

    non_cached_count = len(non_cached_trace_ids)
    avg_non_cached_cost = _q(non_cached_llm_cost / Decimal(non_cached_count)) if non_cached_count > 0 else _ZERO
    cache_savings = calculate_cache_savings_usd(cache_hits, avg_non_cached_cost)
    total_savings = _q(routing_savings + cache_savings)
    cache_hit_rate_pct = round((cache_hits / total_requests) * 100.0, 2) if total_requests else 0.0

    denom = small_reqs + large_reqs + cache_reqs
    model_split = ModelSplitSummary(
        small_requests=small_reqs,
        large_requests=large_reqs,
        cache_requests=cache_reqs,
        small_share_pct=round((small_reqs / denom) * 100.0, 1) if denom else 0.0,
        large_share_pct=round((large_reqs / denom) * 100.0, 1) if denom else 0.0,
        cache_share_pct=round((cache_reqs / denom) * 100.0, 1) if denom else 0.0,
    )

    by_tier = [
        TierBreakdown(
            tier=t_name,
            calls=s["calls"],
            prompt_tokens=s["prompt_tokens"],
            completion_tokens=s["completion_tokens"],
            cost_usd=_fmt(s["cost_usd"]),
            avg_latency_ms=round(s["latency_sum"] / s["calls"], 1) if s["calls"] else 0.0,
        )
        for t_name, s in tier_stats.items()
    ]

    daily_trend: list[DailyCostPoint] = []
    for offset in range(window_days):
        day_key = (start_day + timedelta(days=offset)).isoformat()
        hits = daily_cache_hits[day_key]
        day_cache_saved = calculate_cache_savings_usd(hits, avg_non_cached_cost)
        daily_trend.append(
            DailyCostPoint(
                date=day_key,
                requests=daily_requests[day_key],
                cache_hits=hits,
                total_cost_usd=_fmt(daily_total_cost[day_key]),
                small_cost_usd=_fmt(daily_small_cost[day_key]),
                large_cost_usd=_fmt(daily_large_cost[day_key]),
                routing_savings_usd=_fmt(daily_routing_savings[day_key]),
                cache_savings_usd=_fmt(day_cache_saved),
            )
        )

    top_entries = [
        TopCachedEntry(
            query_normalized=row.query_normalized,
            department=row.department,
            route=getattr(row, "route", None),
            model_tier=getattr(row, "model_tier", None),
            hit_count=int(row.hit_count or 0),
            created_at=row.created_at,
        )
        for row in top_cached
    ]

    return CostsSummaryResponse(
        window_days=window_days,
        total_requests=total_requests,
        cache_hits=cache_hits,
        cache_hit_rate_pct=cache_hit_rate_pct,
        total_cost_usd=_fmt(total_cost),
        llm_cost_usd=_fmt(llm_cost),
        embedding_cost_usd=_fmt(embedding_cost),
        judge_cost_usd=_fmt(judge_cost),
        avg_non_cached_request_cost_usd=_fmt(avg_non_cached_cost),
        routing_savings_usd=_fmt(routing_savings),
        cache_savings_usd=_fmt(cache_savings),
        total_savings_usd=_fmt(total_savings),
        model_split=model_split,
        by_tier=by_tier,
        daily_trend=daily_trend,
        top_cached_entries=top_entries,
    )
