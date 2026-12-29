"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

type EvalSummary = {
  id: string;
  run_name: string;
  dataset_name: string;
  status: string;
  total_cases: number;
  passed_cases: number;
  pass_rate: number;
  routing_accuracy: number | null;
  citation_accuracy: number | null;
  answer_faithfulness: number | null;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
  total_cost_usd: string | null;
  created_at: string;
};

type EvalCase = {
  id: string;
  case_id: string;
  category: string;
  question: string;
  expected_agent: string | null;
  actual_agent: string | null;
  routing_correct: boolean | null;
  citation_valid: boolean | null;
  faithfulness_score: number | null;
  passed: boolean;
  judge_notes: string | null;
  latency_ms: number | null;
  cost_usd: string | null;
};

type DiffEntry = {
  case_id: string;
  category: string;
  question: string;
  base_notes: string | null;
  target_notes: string | null;
};

type EvalDiff = {
  base_run_name: string;
  target_run_name: string;
  newly_failed: DiffEntry[];
  newly_fixed: DiffEntry[];
  still_failing_count: number;
  still_passing_count: number;
};

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001/api"
).replace(/\/$/, "");
const pct = (v: number | null) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`);

export default function EvalsPage() {
  const [runs, setRuns] = useState<EvalSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [cases, setCases] = useState<EvalCase[]>([]);
  const [baseId, setBaseId] = useState<string>("");
  const [targetId, setTargetId] = useState<string>("");
  const [diff, setDiff] = useState<EvalDiff | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [onlyFailed, setOnlyFailed] = useState(false);
  const [isAdmin, setIsAdmin] = useState(false);

  const authHeaders = (): HeadersInit => {
    if (typeof window === "undefined") return {};
    const token =
      window.localStorage.getItem("access_token") ||
      window.localStorage.getItem("atlas_token") ||
      window.localStorage.getItem("token") ||
      "";
    return token ? { Authorization: `Bearer ${token}` } : {};
  };

  const loadRuns = useCallback(async () => {
    setError(null);
    try {
      const meRes = await fetch(`${API_BASE}/auth/me`, { headers: authHeaders() });
      if (meRes.ok) {
        const me = (await meRes.json()) as { role?: string };
        setIsAdmin(String(me.role || "").toLowerCase() === "admin");
      } else {
        setIsAdmin(false);
      }
    } catch {
      setIsAdmin(false);
    }
    const res = await fetch(`${API_BASE}/evaluations`, { headers: authHeaders() });
    if (!res.ok) {
      setError(`Failed to load evaluations (HTTP ${res.status}). Sign in as admin.`);
      return;
    }
    const data: EvalSummary[] = await res.json();
    setRuns(data);
    if (data.length >= 2 && !baseId && !targetId) {
      setBaseId(data[1].id);
      setTargetId(data[0].id);
    }
  }, [baseId, targetId]);

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  const selectRun = async (id: string) => {
    setSelectedId(id);
    const res = await fetch(`${API_BASE}/evaluations/${id}`, { headers: authHeaders() });
    if (!res.ok) {
      setError(`Failed to load run details (HTTP ${res.status})`);
      return;
    }
    const detail = await res.json();
    setCases(detail.cases || []);
  };

  const loadDiff = async () => {
    if (!baseId || !targetId) return;
    const res = await fetch(`${API_BASE}/evaluations/diff?base=${baseId}&target=${targetId}`, {
      headers: authHeaders(),
    });
    if (!res.ok) {
      setError(`Failed to diff runs (HTTP ${res.status})`);
      return;
    }
    setDiff(await res.json());
  };

  const shownCases = onlyFailed ? cases.filter((c) => !c.passed) : cases;

  return (
    <main className="min-h-screen bg-slate-950 px-6 py-8 text-slate-100">
      <div className="mx-auto max-w-7xl space-y-6">
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-4">
          <div>
            <h1 className="text-2xl font-semibold">ATLAS Evaluations</h1>
            <p className="text-sm text-slate-400">
              Golden 180-case suite · routing accuracy, citation accuracy, faithfulness, P50/P95 latency, cost &amp; regression diffs.
            </p>
          </div>
          <div className="flex gap-2">
            <button
              onClick={() => void loadRuns()}
              className="rounded border border-slate-700 px-3 py-1.5 text-xs hover:bg-slate-800"
            >
              Refresh
            </button>
            <Link href="/security" className="rounded border border-slate-700 px-3 py-1.5 text-xs hover:bg-slate-800">
              Security
            </Link>
            <Link href="/traces" className="rounded border border-slate-700 px-3 py-1.5 text-xs hover:bg-slate-800">
              Traces
            </Link>
            <Link href="/my-requests" className="rounded border border-slate-700 px-3 py-1.5 text-xs hover:bg-slate-800">
              My Requests
            </Link>
            {isAdmin && (
              <Link href="/approvals" className="rounded border border-slate-700 px-3 py-1.5 text-xs hover:bg-slate-800">
              Approvals
            </Link>
            )}
            <Link href="/chat" className="rounded border border-slate-700 px-3 py-1.5 text-xs hover:bg-slate-800">
              Back to Chat
            </Link>
          </div>
        </header>

        {error && (
          <div className="rounded border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-sm text-rose-200">{error}</div>
        )}

        <section className="overflow-x-auto rounded border border-slate-800">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-900 text-slate-400">
              <tr>
                <th className="px-3 py-2">Run</th>
                <th className="px-3 py-2">Status</th>
                <th className="px-3 py-2">Pass Rate</th>
                <th className="px-3 py-2">Routing</th>
                <th className="px-3 py-2">Citations</th>
                <th className="px-3 py-2">Faithfulness</th>
                <th className="px-3 py-2">P50 / P95</th>
                <th className="px-3 py-2">Total Cost</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr
                  key={r.id}
                  onClick={() => void selectRun(r.id)}
                  className={`cursor-pointer border-t border-slate-800 hover:bg-slate-900/70 ${
                    selectedId === r.id ? "bg-slate-900" : ""
                  }`}
                >
                  <td className="px-3 py-2 font-medium">{r.run_name}</td>
                  <td className="px-3 py-2">{r.status}</td>
                  <td className="px-3 py-2">
                    {r.passed_cases}/{r.total_cases} ({pct(r.pass_rate)})
                  </td>
                  <td className="px-3 py-2">{pct(r.routing_accuracy)}</td>
                  <td className="px-3 py-2">{pct(r.citation_accuracy)}</td>
                  <td className="px-3 py-2">{pct(r.answer_faithfulness)}</td>
                  <td className="px-3 py-2">
                    {r.p50_latency_ms ?? "—"}ms / {r.p95_latency_ms ?? "—"}ms
                  </td>
                  <td className="px-3 py-2">${r.total_cost_usd ?? "0.000000"}</td>
                </tr>
              ))}
              {runs.length === 0 && (
                <tr>
                  <td colSpan={8} className="px-3 py-6 text-center text-slate-500">
                    No evaluation runs yet. Run backend/scripts/run_eval.py --run to create one.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </section>

        {runs.length >= 2 && (
          <section className="space-y-3 rounded border border-slate-800 bg-slate-900/40 p-4">
            <h2 className="text-sm font-semibold">Run-to-Run Diff</h2>
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <select
                value={baseId}
                onChange={(e) => setBaseId(e.target.value)}
                className="rounded border border-slate-700 bg-slate-950 px-2 py-1"
              >
                {runs.map((r) => (
                  <option key={r.id} value={r.id}>
                    Base: {r.run_name}
                  </option>
                ))}
              </select>
              <select
                value={targetId}
                onChange={(e) => setTargetId(e.target.value)}
                className="rounded border border-slate-700 bg-slate-950 px-2 py-1"
              >
                {runs.map((r) => (
                  <option key={r.id} value={r.id}>
                    Target: {r.run_name}
                  </option>
                ))}
              </select>
              <button onClick={() => void loadDiff()} className="rounded bg-indigo-600 px-3 py-1 font-medium hover:bg-indigo-500">
                Compare Runs
              </button>
            </div>
            {diff && (
              <div className="grid gap-4 md:grid-cols-2">
                <div className="rounded border border-rose-500/30 bg-rose-500/5 p-3">
                  <h3 className="mb-2 text-xs font-semibold text-rose-300">
                    Newly Failed ({diff.newly_failed.length})
                  </h3>
                  {diff.newly_failed.map((c) => (
                    <div key={c.case_id} className="mb-2 border-t border-rose-500/20 pt-2 text-xs">
                      <div className="font-mono">{c.case_id} · {c.category}</div>
                      <div className="text-slate-300">{c.question}</div>
                      <div className="text-rose-300">{c.target_notes}</div>
                    </div>
                  ))}
                </div>
                <div className="rounded border border-emerald-500/30 bg-emerald-500/5 p-3">
                  <h3 className="mb-2 text-xs font-semibold text-emerald-300">
                    Newly Fixed ({diff.newly_fixed.length})
                  </h3>
                  {diff.newly_fixed.map((c) => (
                    <div key={c.case_id} className="mb-2 border-t border-emerald-500/20 pt-2 text-xs">
                      <div className="font-mono">{c.case_id} · {c.category}</div>
                      <div className="text-slate-300">{c.question}</div>
                      <div className="text-emerald-300">{c.target_notes}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>
        )}

        {selectedId && (
          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Per-Case Results ({shownCases.length})</h2>
              <label className="flex items-center gap-2 text-xs text-slate-300">
                <input type="checkbox" checked={onlyFailed} onChange={(e) => setOnlyFailed(e.target.checked)} />
                Show failed only
              </label>
            </div>
            <div className="overflow-x-auto rounded border border-slate-800">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-900 text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Case</th>
                    <th className="px-3 py-2">Category</th>
                    <th className="px-3 py-2">Question</th>
                    <th className="px-3 py-2">Route</th>
                    <th className="px-3 py-2">Faithfulness</th>
                    <th className="px-3 py-2">Latency</th>
                    <th className="px-3 py-2">Status / Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {shownCases.map((c) => (
                    <tr
                      key={c.id}
                      className={`border-t border-slate-800 ${c.passed ? "" : "bg-rose-500/10"}`}
                    >
                      <td className="px-3 py-2 font-mono">{c.case_id}</td>
                      <td className="px-3 py-2">{c.category}</td>
                      <td className="max-w-sm px-3 py-2">{c.question}</td>
                      <td className="px-3 py-2 font-mono">
                        {c.expected_agent} → {c.actual_agent}
                      </td>
                      <td className="px-3 py-2">{pct(c.faithfulness_score)}</td>
                      <td className="px-3 py-2">{c.latency_ms ?? 0}ms</td>
                      <td className={`px-3 py-2 ${c.passed ? "text-emerald-300" : "text-rose-300"}`}>
                        {c.passed ? "PASS" : "FAIL"} · {c.judge_notes}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </div>
    </main>
  );
}
