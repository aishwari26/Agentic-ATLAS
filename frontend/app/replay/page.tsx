"use client";

import { useState } from "react";
import Link from "next/link";
import { STEPS, type ReplayStep } from "./replayData";

const BADGE_CLS: Record<ReplayStep["badgeTone"], string> = {
  emerald: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  cyan: "border-cyan-500/40 bg-cyan-500/10 text-cyan-300",
  rose: "border-rose-500/40 bg-rose-500/10 text-rose-300",
  amber: "border-amber-500/40 bg-amber-500/10 text-amber-300",
  violet: "border-violet-500/40 bg-violet-500/10 text-violet-300",
};

export default function ReplayPage() {
  const [idx, setIdx] = useState(0);
  const step = STEPS[idx];

  return (
    <main className="min-h-screen bg-slate-950 px-4 py-8 text-slate-100">
      <div className="mx-auto max-w-5xl space-y-6">
        <header className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-800 pb-5">
          <div>
            <div className="inline-block rounded-full border border-cyan-500/30 bg-cyan-500/10 px-2.5 py-0.5 text-[11px] font-medium text-cyan-300">
              Static Recorded Walkthrough · Zero Cold Start · Zero LLM Quota
            </div>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight">ATLAS Live Demo Replay</h1>
            <p className="mt-1 max-w-2xl text-sm text-slate-400">
              Real outputs captured Dec 30, 2026 from Vercel + Render Free + Neon (pgvector) + Upstash Redis.
            </p>
          </div>
          <div className="flex gap-2">
            <Link href="/" className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800">Sign In / Live App</Link>
            <Link href="/evals" className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800">Live /evals</Link>
          </div>
        </header>

        <nav aria-label="Replay steps" className="flex flex-wrap gap-2">
          {STEPS.map((item, i) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setIdx(i)}
              className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                i === idx
                  ? "border-cyan-400/70 bg-cyan-500/15 text-cyan-200"
                  : "border-slate-800 bg-slate-900/70 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              }`}
            >
              {item.tab}
            </button>
          ))}
        </nav>

        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 shadow-lg">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <span className={`inline-block rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${BADGE_CLS[step.badgeTone]}`}>{step.badge}</span>
              <h2 className="mt-2 text-lg font-semibold text-white">{step.title}</h2>
              <p className="mt-1 text-xs text-slate-400">{step.subtitle}</p>
            </div>
            <span className="text-xs text-slate-500">Step {idx + 1} of {STEPS.length}</span>
          </div>

          <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
            {step.telemetry.map((m) => (
              <div key={m.label} className="rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2">
                <div className="text-[10px] uppercase tracking-wide text-slate-500">{m.label}</div>
                <div className="mt-0.5 truncate font-mono text-xs text-slate-200">{m.value}</div>
              </div>
            ))}
          </div>

          {step.query && (
            <div className="mt-5 rounded-lg border border-slate-800 bg-slate-950 p-3.5">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">User Prompt</div>
              <p className="mt-1 text-sm text-slate-200">{step.query}</p>
            </div>
          )}

          <div className="mt-4 rounded-lg border border-slate-800 bg-slate-950/50 p-4">
            <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">Observed Result</div>
            <ul className="mt-2 space-y-2 text-sm leading-relaxed text-slate-200">
              {step.answerLines.map((ln, i) => (
                <li key={i} className="flex gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-cyan-400/70" />
                  <span>{ln}</span>
                </li>
              ))}
            </ul>
          </div>

          {step.citations && (
            <div className="mt-4">
              <div className="mb-2 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                Evidence Vault ({step.citations.length} verified {step.citations.length === 1 ? "chunk" : "chunks"})
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {step.citations.map((c) => (
                  <div key={c.chunk} className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 font-mono text-[10px] text-cyan-300">{c.code}</span>
                      <span className="font-mono text-[10px] text-slate-500">{c.page} · {c.chunk}</span>
                    </div>
                    <div className="mt-1.5 text-xs font-medium text-slate-200">{c.title}</div>
                    <div className="text-[11px] text-slate-400">{c.section}</div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {step.auditRows && (
            <div className="mt-4 rounded-lg border border-rose-500/30 bg-rose-950/20 p-4">
              <div className="mb-2 text-[10px] font-semibold uppercase tracking-wide text-rose-300">Logged /security Event</div>
              <div className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
                {step.auditRows.map((row) => (
                  <div key={row.label}><span className="text-slate-500">{row.label}: </span><span className="font-mono text-slate-200">{row.value}</span></div>
                ))}
              </div>
            </div>
          )}

          {step.evalTable && (
            <div className="mt-4 overflow-x-auto rounded-lg border border-slate-800">
              <table className="w-full min-w-[640px] border-collapse text-left text-xs">
                <thead className="bg-slate-950 text-[10px] uppercase tracking-wide text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Run</th><th className="px-3 py-2">Cases</th><th className="px-3 py-2">Pass</th>
                    <th className="px-3 py-2">Routing</th><th className="px-3 py-2">Citations</th><th className="px-3 py-2">Faithfulness</th>
                    <th className="px-3 py-2">P50 / P95</th><th className="px-3 py-2">Cost</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800 bg-slate-950/50 font-mono">
                  {step.evalTable.map((r) => (
                    <tr key={r.run}>
                      <td className="px-3 py-2 text-slate-200">{r.run}</td><td className="px-3 py-2 text-slate-400">{r.cases}</td>
                      <td className="px-3 py-2 text-slate-300">{r.passRate}</td><td className="px-3 py-2 text-emerald-300">{r.routing}</td>
                      <td className="px-3 py-2 text-cyan-300">{r.citations}</td><td className="px-3 py-2 text-slate-300">{r.faithfulness}</td>
                      <td className="px-3 py-2 text-slate-300">{r.latency}</td><td className="px-3 py-2 text-slate-300">{r.cost}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {step.note && <p className="mt-4 border-t border-slate-800 pt-3 text-[11px] text-slate-400">{step.note}</p>}

          <div className="mt-5 flex justify-between">
            <button type="button" disabled={idx === 0} onClick={() => setIdx((i) => Math.max(0, i - 1))} className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-40">← Previous</button>
            <button type="button" disabled={idx === STEPS.length - 1} onClick={() => setIdx((i) => Math.min(STEPS.length - 1, i + 1))} className="rounded-lg bg-cyan-500 px-3.5 py-1.5 text-xs font-semibold text-slate-950 hover:bg-cyan-400 disabled:opacity-40">Next →</button>
          </div>
        </section>
      </div>
    </main>
  );
}
