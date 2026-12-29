"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

interface SecurityEventItem {
  id: string;
  timestamp: string;
  trace_id: string | null;
  event_type: "pii" | "injection" | "rbac" | "policy";
  severity: "low" | "medium" | "high";
  route: string | null;
  rule_id: string | null;
  detector: string | null;
  action_taken: string;
  detail: string;
}

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001/api"
).replace(/\/+$/, "");

function getToken(): string {
  if (typeof window === "undefined") return "";
  return (
    window.localStorage.getItem("access_token") ||
    window.localStorage.getItem("atlas_token") ||
    window.localStorage.getItem("token") ||
    ""
  );
}

function severityBadgeClass(severity: string): string {
  if (severity === "high") {
    return "bg-red-500/15 text-red-700 border-red-500/30 dark:text-red-300";
  }
  if (severity === "medium") {
    return "bg-amber-500/15 text-amber-800 border-amber-500/30 dark:text-amber-300";
  }
  return "bg-sky-500/15 text-sky-800 border-sky-500/30 dark:text-sky-300";
}

function typeBadgeClass(eventType: string): string {
  switch (eventType) {
    case "injection":
      return "bg-rose-100 text-rose-800 dark:bg-rose-900/30 dark:text-rose-200";
    case "rbac":
      return "bg-purple-100 text-purple-800 dark:bg-purple-900/30 dark:text-purple-200";
    case "policy":
      return "bg-orange-100 text-orange-800 dark:bg-orange-900/30 dark:text-orange-200";
    default:
      return "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-200";
  }
}

export default function SecurityEventsPage() {
  const [events, setEvents] = useState<SecurityEventItem[]>([]);
  const [eventType, setEventType] = useState("");
  const [severity, setSeverity] = useState("");
  const [routeFilter, setRouteFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadEvents = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ limit: "100" });
      if (eventType) params.set("event_type", eventType);
      if (severity) params.set("severity", severity);
      if (routeFilter) params.set("route", routeFilter);

      const token = getToken();
      const res = await fetch(`${API_BASE}/security/events?${params.toString()}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data: SecurityEventItem[] = await res.json();
      setEvents(data);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to load events";
      setError(`${msg} (Sign in as admin@acme-demo.com if you see 401/403.)`);
      setEvents([]);
    } finally {
      setLoading(false);
    }
  }, [eventType, severity, routeFilter]);

  useEffect(() => {
    void loadEvents();
  }, [loadEvents]);

  return (
    <main className="mx-auto max-w-7xl px-6 py-8">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">ATLAS Security Events</h1>
          <p className="text-sm text-zinc-500">
            Admin view of PII redactions, blocked injections, RBAC denials, and deterministic policy rules. No raw PII is stored.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={eventType}
            onChange={(e) => setEventType(e.target.value)}
            className="rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
          >
            <option value="">All types</option>
            <option value="pii">PII</option>
            <option value="injection">Injection</option>
            <option value="rbac">RBAC</option>
            <option value="policy">Policy</option>
          </select>
          <select
            value={severity}
            onChange={(e) => setSeverity(e.target.value)}
            className="rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
          >
            <option value="">All severities</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>
          <select
            value={routeFilter}
            onChange={(e) => setRouteFilter(e.target.value)}
            className="rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
          >
            <option value="">All routes</option>
            <option value="hr">HR</option>
            <option value="it">IT</option>
            <option value="finance">Finance</option>
            <option value="general">General</option>
            <option value="blocked">Blocked</option>
          </select>
          <button
            onClick={() => void loadEvents()}
            className="rounded-md bg-zinc-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-zinc-800 dark:bg-zinc-100 dark:text-zinc-900"
          >
            Refresh
          </button>
          <Link
            href="/my-requests"
            className="rounded-md border border-zinc-300 px-3 py-1.5 text-sm hover:bg-zinc-100 dark:border-zinc-700 dark:hover:bg-zinc-800"
          >
            My Requests
          </Link>
          <Link
            href="/traces"
            className="rounded-md border border-zinc-300 px-3 py-1.5 text-sm hover:bg-zinc-100 dark:border-zinc-700 dark:hover:bg-zinc-800"
          >
            Traces
          </Link>
          <Link
            href="/chat"
            className="rounded-md border border-zinc-300 px-3 py-1.5 text-sm hover:bg-zinc-100 dark:border-zinc-700 dark:hover:bg-zinc-800"
          >
            Back to Chat
          </Link>
        </div>
      </div>

      {error && (
        <div className="mb-4 rounded-md border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
          {error}
        </div>
      )}

      <div className="overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-800">
        <table className="min-w-full divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
          <thead className="bg-zinc-50 dark:bg-zinc-900/60">
            <tr>
              <th className="px-4 py-3 text-left font-medium">Timestamp</th>
              <th className="px-4 py-3 text-left font-medium">Type</th>
              <th className="px-4 py-3 text-left font-medium">Severity</th>
              <th className="px-4 py-3 text-left font-medium">Route</th>
              <th className="px-4 py-3 text-left font-medium">Rule / Detector</th>
              <th className="px-4 py-3 text-left font-medium">Action</th>
              <th className="px-4 py-3 text-left font-medium">Detail</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-200 bg-white dark:divide-zinc-800 dark:bg-zinc-950">
            {loading ? (
              <tr>
                <td colSpan={7} className="px-4 py-8 text-center text-zinc-500">
                  Loading security events...
                </td>
              </tr>
            ) : events.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-8 text-center text-zinc-500">
                  No security events match the current filter.
                </td>
              </tr>
            ) : (
              events.map((ev) => (
                <tr key={ev.id} className="hover:bg-zinc-50 dark:hover:bg-zinc-900/40">
                  <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-zinc-500">
                    {new Date(ev.timestamp).toLocaleString()}
                  </td>
                  <td className="px-4 py-3">
                    <span className={`inline-flex rounded px-2 py-0.5 text-xs font-medium uppercase ${typeBadgeClass(ev.event_type)}`}>
                      {ev.event_type}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <span className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-semibold uppercase ${severityBadgeClass(ev.severity)}`}>
                      {ev.severity}
                    </span>
                  </td>
                  <td className="px-4 py-3 font-mono text-xs">{ev.route || "-"}</td>
                  <td className="px-4 py-3 font-mono text-xs">
                    {ev.rule_id || "-"}
                    {ev.detector ? <span className="ml-1 text-zinc-400">({ev.detector})</span> : null}
                  </td>
                  <td className="px-4 py-3 text-xs font-medium">{ev.action_taken}</td>
                  <td className="max-w-md px-4 py-3 text-xs text-zinc-700 dark:text-zinc-300">
                    {ev.detail}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </main>
  );
}
