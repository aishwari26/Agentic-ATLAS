"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

interface TraceSummary {
  id: string;
  conversation_id: string | null;
  user_query_redacted: string;
  route: string;
  complexity: string;
  model_tier_used: string;
  cache_hit: boolean;
  status: string;
  failed_step_number: number | null;
  total_latency_ms: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_cost_usd: string | number;
  created_at: string;
  step_count: number;
  failed_steps_count: number;
  retry_count: number;
}

interface TraceStep {
  id: string;
  step_number: number;
  step_type: string;
  agent_name: string;
  tool_name: string | null;
  input: Record<string, unknown>;
  output: Record<string, unknown>;
  status: string;
  error_message: string | null;
  latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: string | number;
}

interface TraceDetail extends TraceSummary {
  steps: TraceStep[];
}

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001/api"
).replace(/\/+$/, "");

function getToken(): string {
  if (typeof window === "undefined") return "";
  return (
    window.localStorage.getItem("atlas_token") ||
    window.localStorage.getItem("access_token") ||
    window.localStorage.getItem("token") ||
    ""
  );
}

export default function AdminTracesPage() {
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [selected, setSelected] = useState<TraceDetail | null>(null);
  const [routeFilter, setRouteFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(true);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [error, setError] = useState<string>("");

  const authHeaders = useMemo((): HeadersInit => {
    const token = getToken();
    return token ? { Authorization: `Bearer ${token}` } : {};
  }, []);

  const loadDetail = useCallback(
    async (traceId: string) => {
      setDetailLoading(true);
      try {
        const res = await fetch(`${API_BASE}/traces/${traceId}`, {
          headers: authHeaders,
        });
        if (!res.ok) {
          const body = await res.json().catch(() => ({}));
          throw new Error(body?.detail || body?.message || `HTTP ${res.status}`);
        }
        const data: TraceDetail = await res.json();
        setSelected(data);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load trace timeline.");
      } finally {
        setDetailLoading(false);
      }
    },
    [authHeaders]
  );

  const loadTraces = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams({ limit: "50" });
      if (routeFilter) params.set("route", routeFilter);
      if (statusFilter) params.set("status", statusFilter);

      const res = await fetch(`${API_BASE}/traces?${params.toString()}`, {
        headers: authHeaders,
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body?.detail || body?.message || `HTTP ${res.status}`);
      }
      const rows: TraceSummary[] = await res.json();
      setTraces(rows);
      if (rows.length > 0) {
        const keepId =
          selected && rows.some((r) => r.id === selected.id) ? selected.id : rows[0].id;
        await loadDetail(keepId);
      } else {
        setSelected(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to fetch traces.");
    } finally {
      setLoading(false);
    }
  }, [authHeaders, loadDetail, routeFilter, statusFilter, selected]);

  useEffect(() => {
    void loadTraces();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [routeFilter, statusFilter]);

  const jumpToStep = (stepNumber: number) => {
    const el = document.getElementById(`trace-step-${stepNumber}`);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  };

  return (
    <main className="min-h-screen bg-zinc-950 text-zinc-100 p-6">
      <div className="max-w-7xl mx-auto space-y-6">
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-zinc-800 pb-4">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">ATLAS Execution Traces</h1>
            <p className="text-sm text-zinc-400">
              Admin timeline for routing, retrieval, tool calls, retries, and verification.
            </p>
          </div>
          <div className="flex items-center gap-3">
            <select
              value={routeFilter}
              onChange={(e) => setRouteFilter(e.target.value)}
              className="bg-zinc-900 border border-zinc-700 rounded px-3 py-1.5 text-sm"
            >
              <option value="">All routes</option>
              <option value="hr">HR</option>
              <option value="it">IT</option>
              <option value="finance">Finance</option>
              <option value="general">General</option>
            </select>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="bg-zinc-900 border border-zinc-700 rounded px-3 py-1.5 text-sm"
            >
              <option value="">All statuses</option>
              <option value="success">Success</option>
              <option value="failed">Failed</option>
              <option value="needs_approval">Needs Approval</option>
              <option value="blocked">Blocked</option>
            </select>
            <button
              onClick={() => void loadTraces()}
              className="bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 rounded px-3 py-1.5 text-sm"
            >
              Refresh
            </button>
            <Link
              href="/my-requests"
              className="bg-zinc-800 hover:bg-zinc-700 border border-zinc-700 rounded px-3 py-1.5 text-sm"
            >
              My Requests
            </Link>
            <Link
              href="/chat"
              className="bg-amber-500/15 text-amber-300 border border-amber-500/40 rounded px-3 py-1.5 text-sm"
            >
              Back to Chat
            </Link>
          </div>
        </header>

        {error && (
          <div className="rounded border border-red-500/40 bg-red-950/40 px-4 py-3 text-sm text-red-200">
            {error} (Sign in as <span className="font-mono">admin@acme-demo.com</span> if you see 401/403.)
          </div>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          <section className="lg:col-span-5 space-y-2">
            <div className="text-xs uppercase tracking-wider text-zinc-400 px-1">
              Recent Requests ({traces.length})
            </div>
            {loading ? (
              <div className="text-sm text-zinc-400 p-4">Loading traces...</div>
            ) : traces.length === 0 ? (
              <div className="rounded border border-zinc-800 p-4 text-sm text-zinc-400">
                No traces match the current filter.
              </div>
            ) : (
              <div className="space-y-2 max-h-[75vh] overflow-y-auto pr-1">
                {traces.map((t) => {
                  const active = selected?.id === t.id;
                  const isFailed = t.status === "failed" || t.failed_steps_count > 0;
                  return (
                    <button
                      key={t.id}
                      onClick={() => void loadDetail(t.id)}
                      className={`w-full text-left rounded-lg border p-3 transition ${
                        active
                          ? "border-amber-400/70 bg-zinc-900"
                          : isFailed
                          ? "border-red-500/40 bg-red-950/15 hover:bg-red-950/25"
                          : "border-zinc-800 bg-zinc-900/50 hover:bg-zinc-900"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-mono uppercase text-amber-300">{t.route}</span>
                        <span
                          className={`px-2 py-0.5 rounded font-medium ${
                            isFailed
                              ? "bg-red-500/20 text-red-300 border border-red-500/40"
                              : "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
                          }`}
                        >
                          {t.status}
                        </span>
                      </div>
                      <div className="mt-1.5 text-sm font-medium line-clamp-2">
                        {t.user_query_redacted}
                      </div>
                      <div className="mt-2 flex flex-wrap gap-3 text-[11px] text-zinc-400 font-mono">
                        <span>{t.total_latency_ms}ms</span>
                        <span>${Number(t.total_cost_usd).toFixed(6)}</span>
                        <span>{t.step_count} steps</span>
                        {t.retry_count > 0 && (
                          <span className="text-amber-300">{t.retry_count} retries</span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          <section className="lg:col-span-7 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 space-y-4">
            {detailLoading ? (
              <div className="text-sm text-zinc-400">Loading timeline...</div>
            ) : !selected ? (
              <div className="text-sm text-zinc-400">Select a trace to inspect its timeline.</div>
            ) : (
              <>
                <div className="border-b border-zinc-800 pb-3 flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="text-xs font-mono text-zinc-400">{selected.id}</div>
                    <h2 className="text-base font-semibold mt-1">{selected.user_query_redacted}</h2>
                  </div>
                  <div className="text-right text-xs font-mono text-zinc-300 space-y-1">
                    <div>
                      route={selected.route} · tier={selected.model_tier_used}
                    </div>
                    <div>
                      tokens={selected.total_prompt_tokens + selected.total_completion_tokens} · cost=$
                      {Number(selected.total_cost_usd).toFixed(6)}
                    </div>
                  </div>
                </div>

                <div className="space-y-3">
                  {selected.steps.map((step, idx) => {
                    const isFailed = step.status === "failed";
                    const nextStep = selected.steps[idx + 1];
                    const hasLinkedRetry =
                      isFailed &&
                      nextStep &&
                      (nextStep.step_type === "retry" || nextStep.step_number > step.step_number);

                    return (
                      <div
                        key={step.id}
                        id={`trace-step-${step.step_number}`}
                        className={`rounded-lg border p-3.5 ${
                          isFailed
                            ? "border-red-500/60 bg-red-950/30"
                            : "border-zinc-800 bg-zinc-950/70"
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2 text-xs font-mono">
                            <span className="px-1.5 py-0.5 rounded bg-zinc-800 text-zinc-200">
                              #{step.step_number}
                            </span>
                            <span className="uppercase text-sky-300">{step.step_type}</span>
                            <span className="text-zinc-400">{step.agent_name}</span>
                            {step.tool_name && (
                              <span className="text-amber-300">tool={step.tool_name}</span>
                            )}
                          </div>
                          <div className="flex items-center gap-2 text-xs font-mono">
                            <span className="text-zinc-400">{step.latency_ms}ms</span>
                            <span
                              className={`px-2 py-0.5 rounded ${
                                isFailed
                                  ? "bg-red-500/25 text-red-200 border border-red-500/50"
                                  : "bg-zinc-800 text-zinc-200"
                              }`}
                            >
                              {step.status}
                            </span>
                          </div>
                        </div>

                        {step.error_message && (
                          <div className="mt-2 rounded bg-red-950/80 border border-red-500/40 px-3 py-2 text-xs text-red-200 whitespace-pre-wrap">
                            {step.error_message}
                          </div>
                        )}

                        {hasLinkedRetry && (
                          <div className="mt-2">
                            <button
                              onClick={() => jumpToStep(nextStep.step_number)}
                              className="text-xs text-amber-300 hover:underline font-mono"
                            >
                              Jump to linked retry / next step #{nextStep.step_number} →
                            </button>
                          </div>
                        )}

                        <details className="mt-2 text-xs">
                          <summary className="cursor-pointer text-zinc-400 hover:text-zinc-200">
                            Payload (in / out)
                          </summary>
                          <pre className="mt-1.5 p-2 rounded bg-zinc-900 overflow-x-auto text-[11px] text-zinc-300">
                            {JSON.stringify({ input: step.input, output: step.output }, null, 2)}
                          </pre>
                        </details>
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </section>
        </div>
      </div>
    </main>
  );
}
