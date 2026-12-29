"use client";

import { useEffect, useState } from "react";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001/api"
).replace(/\/$/, "");

interface TierBreakdown {
  tier: string;
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: string;
  avg_latency_ms: number;
}

interface ModelSplitSummary {
  small_requests: number;
  large_requests: number;
  cache_requests: number;
  small_share_pct: number;
  large_share_pct: number;
  cache_share_pct: number;
}

interface DailyCostPoint {
  date: string;
  requests: number;
  cache_hits: number;
  total_cost_usd: string;
  small_cost_usd: string;
  large_cost_usd: string;
  routing_savings_usd: string;
  cache_savings_usd: string;
}

interface TopCachedEntry {
  query_normalized: string;
  department: string;
  route: string | null;
  model_tier: string | null;
  hit_count: number;
  created_at: string;
}

interface CostsSummary {
  window_days: number;
  total_requests: number;
  cache_hits: number;
  cache_hit_rate_pct: number;
  total_cost_usd: string;
  llm_cost_usd: string;
  embedding_cost_usd: string;
  judge_cost_usd: string;
  avg_non_cached_request_cost_usd: string;
  routing_savings_usd: string;
  cache_savings_usd: string;
  total_savings_usd: string;
  model_split: ModelSplitSummary;
  by_tier: TierBreakdown[];
  daily_trend: DailyCostPoint[];
  top_cached_entries: TopCachedEntry[];
}

function DailyTrendChart({ points }: { points: DailyCostPoint[] }) {
  const width = 760;
  const height = 220;
  const padL = 48;
  const padR = 16;
  const padT = 16;
  const padB = 34;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const maxVal = Math.max(
    0.0001,
    ...points.map(
      (p) =>
        Number(p.total_cost_usd) +
        Number(p.routing_savings_usd) +
        Number(p.cache_savings_usd)
    )
  );
  const slotW = points.length > 0 ? innerW / points.length : innerW;
  const barW = Math.max(4, Math.min(24, slotW * 0.65));

  return (
    <div className="w-full overflow-x-auto">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-56 w-full min-w-[540px]"
        role="img"
        aria-label="Daily cost and savings trend chart"
      >
        {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
          const y = padT + innerH * (1 - frac);
          return (
            <g key={frac}>
              <line
                x1={padL}
                y1={y}
                x2={width - padR}
                y2={y}
                stroke="currentColor"
                strokeOpacity={0.12}
              />
              <text
                x={padL - 6}
                y={y + 4}
                textAnchor="end"
                fontSize={10}
                fill="currentColor"
                opacity={0.65}
              >
                ${(maxVal * frac).toFixed(4)}
              </text>
            </g>
          );
        })}

        {points.map((p, idx) => {
          const cost = Number(p.total_cost_usd);
          const saved = Number(p.routing_savings_usd) + Number(p.cache_savings_usd);
          const costH = (cost / maxVal) * innerH;
          const savedH = (saved / maxVal) * innerH;
          const x = padL + idx * slotW + (slotW - barW) / 2;
          const yCost = padT + innerH - costH;
          const ySaved = yCost - savedH;
          const labelEvery = Math.max(1, Math.ceil(points.length / 8));

          return (
            <g key={p.date}>
              <title>
                {`${p.date}\nRequests: ${p.requests} (Cache hits: ${p.cache_hits})\nCost: $${p.total_cost_usd}\nRouting saved: $${p.routing_savings_usd}\nCache saved: $${p.cache_savings_usd}`}
              </title>
              {costH > 0 && (
                <rect
                  x={x}
                  y={yCost}
                  width={barW}
                  height={costH}
                  rx={2}
                  className="fill-slate-900 dark:fill-slate-200"
                />
              )}
              {savedH > 0 && (
                <rect
                  x={x}
                  y={ySaved}
                  width={barW}
                  height={savedH}
                  rx={2}
                  className="fill-emerald-500/80"
                />
              )}
              {idx % labelEvery === 0 && (
                <text
                  x={x + barW / 2}
                  y={height - 10}
                  textAnchor="middle"
                  fontSize={10}
                  fill="currentColor"
                  opacity={0.7}
                >
                  {p.date.slice(5)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export default function CostsPage() {
  const [days, setDays] = useState(30);
  const [data, setData] = useState<CostsSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const token =
          typeof window !== "undefined" ? localStorage.getItem("access_token") : null;
        const res = await fetch(`${API_BASE}/costs/summary?days=${days}`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        });
        if (!res.ok) {
          throw new Error(
            res.status === 403 || res.status === 401
              ? "Admin access is required to view the cost dashboard."
              : `Failed to load cost metrics (HTTP ${res.status})`
          );
        }
        const json: CostsSummary = await res.json();
        if (active) setData(json);
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : "Failed to load costs.");
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    return () => {
      active = false;
    };
  }, [days]);

  return (
    <main className="mx-auto max-w-6xl space-y-6 px-6 py-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Cost Control &amp; Savings</h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Read-only rollups across recorded traces, model calls, and semantic cache hits.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {[7, 14, 30, 90].map((d) => (
            <button
              key={d}
              onClick={() => setDays(d)}
              className={`rounded-md border px-3 py-1.5 text-sm font-medium ${
                days === d
                  ? "border-slate-900 bg-slate-900 text-white dark:border-white dark:bg-white dark:text-slate-900"
                  : "border-slate-300 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
              }`}
            >
              {d}d
            </button>
          ))}
        </div>
      </div>

      {loading && <p className="text-sm text-slate-500">Loading metrics...</p>}
      {error && (
        <div className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/50 dark:text-red-200">
          {error}
        </div>
      )}

      {data && !loading && (
        <>
          <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
              <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                Total Requests
              </p>
              <p className="mt-1 text-2xl font-semibold">{data.total_requests}</p>
              <p className="mt-1 text-xs text-slate-500">
                Avg non-cached: ${data.avg_non_cached_request_cost_usd}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
              <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                Cache Hit Rate
              </p>
              <p className="mt-1 text-2xl font-semibold text-emerald-600 dark:text-emerald-400">
                {data.cache_hit_rate_pct.toFixed(1)}%
              </p>
              <p className="mt-1 text-xs text-slate-500">{data.cache_hits} zero-LLM-cost hits</p>
            </div>
            <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
              <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                Total Cost
              </p>
              <p className="mt-1 text-2xl font-semibold">${data.total_cost_usd}</p>
              <p className="mt-1 text-xs text-slate-500">
                LLM ${data.llm_cost_usd} &middot; Emb ${data.embedding_cost_usd}
              </p>
            </div>
            <div className="rounded-xl border border-emerald-200 bg-emerald-50/40 p-4 dark:border-emerald-900 dark:bg-emerald-950/30">
              <p className="text-xs font-medium uppercase tracking-wide text-emerald-700 dark:text-emerald-300">
                Estimated Savings
              </p>
              <p className="mt-1 text-2xl font-semibold text-emerald-700 dark:text-emerald-300">
                ${data.total_savings_usd}
              </p>
              <p className="mt-1 text-xs text-emerald-800/80 dark:text-emerald-200/80">
                Routing ${data.routing_savings_usd} &middot; Cache ${data.cache_savings_usd}
              </p>
            </div>
          </section>

          <section className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
            <h2 className="text-base font-semibold">Small vs. Large vs. Cached Split</h2>
            <div className="mt-3 flex h-4 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
              <div
                style={{ width: `${data.model_split.small_share_pct}%` }}
                className="bg-sky-500"
                title={`SMALL: ${data.model_split.small_requests}`}
              />
              <div
                style={{ width: `${data.model_split.large_share_pct}%` }}
                className="bg-slate-900 dark:bg-slate-300"
                title={`LARGE: ${data.model_split.large_requests}`}
              />
              <div
                style={{ width: `${data.model_split.cache_share_pct}%` }}
                className="bg-emerald-500"
                title={`CACHED: ${data.model_split.cache_requests}`}
              />
            </div>
            <div className="mt-3 flex flex-wrap gap-6 text-xs text-slate-600 dark:text-slate-300">
              <span>
                <span className="mr-1.5 inline-block h-2.5 w-2.5 rounded-sm bg-sky-500" />
                SMALL: {data.model_split.small_requests} ({data.model_split.small_share_pct}%)
              </span>
              <span>
                <span className="mr-1.5 inline-block h-2.5 w-2.5 rounded-sm bg-slate-900 dark:bg-slate-300" />
                LARGE: {data.model_split.large_requests} ({data.model_split.large_share_pct}%)
              </span>
              <span>
                <span className="mr-1.5 inline-block h-2.5 w-2.5 rounded-sm bg-emerald-500" />
                CACHED: {data.model_split.cache_requests} ({data.model_split.cache_share_pct}%)
              </span>
            </div>
          </section>

          <section className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold">
                Daily Cost vs. Estimated Savings ({data.window_days}d)
              </h2>
              <div className="flex gap-4 text-xs text-slate-500">
                <span>
                  <span className="mr-1 inline-block h-2.5 w-2.5 rounded-sm bg-slate-900 dark:bg-slate-200" />
                  Actual Cost
                </span>
                <span>
                  <span className="mr-1 inline-block h-2.5 w-2.5 rounded-sm bg-emerald-500/80" />
                  Estimated Savings
                </span>
              </div>
            </div>
            <DailyTrendChart points={data.daily_trend} />
          </section>

          <section className="grid gap-6 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
              <h2 className="mb-3 text-base font-semibold">Usage by Model Tier</h2>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800">
                    <tr>
                      <th className="py-2 pr-3">Tier</th>
                      <th className="py-2 pr-3">Calls</th>
                      <th className="py-2 pr-3">In / Out Tokens</th>
                      <th className="py-2 pr-3">Avg ms</th>
                      <th className="py-2 text-right">Cost</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.by_tier.map((row) => (
                      <tr key={row.tier} className="border-b border-slate-100 dark:border-slate-800/60">
                        <td className="py-2 pr-3 font-medium uppercase">{row.tier}</td>
                        <td className="py-2 pr-3">{row.calls}</td>
                        <td className="py-2 pr-3 text-xs text-slate-500">
                          {row.prompt_tokens.toLocaleString()} / {row.completion_tokens.toLocaleString()}
                        </td>
                        <td className="py-2 pr-3 text-xs">{row.avg_latency_ms}</td>
                        <td className="py-2 text-right font-mono">${row.cost_usd}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
              <h2 className="mb-3 text-base font-semibold">Top Cached Queries</h2>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800">
                    <tr>
                      <th className="py-2 pr-3">Query</th>
                      <th className="py-2 pr-3">Route</th>
                      <th className="py-2 text-right">Hits</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.top_cached_entries.length === 0 ? (
                      <tr>
                        <td colSpan={3} className="py-4 text-xs text-slate-500">
                          No cached queries yet.
                        </td>
                      </tr>
                    ) : (
                      data.top_cached_entries.map((entry, idx) => (
                        <tr
                          key={`${entry.query_normalized}-${idx}`}
                          className="border-b border-slate-100 dark:border-slate-800/60"
                        >
                          <td className="max-w-[260px] truncate py-2 pr-3 text-xs">
                            {entry.query_normalized}
                          </td>
                          <td className="py-2 pr-3 text-xs uppercase text-slate-500">
                            {entry.route || entry.department}
                          </td>
                          <td className="py-2 text-right font-mono font-medium">
                            {entry.hit_count}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
        </>
      )}
    </main>
  );
}
