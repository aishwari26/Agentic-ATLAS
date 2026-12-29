"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ACCESS_TOKEN_STORAGE_KEY } from "@/lib/chatStream";

interface MyApprovalItem {
  id: string;
  action_type: string;
  risk_level: string;
  reason: string | null;
  status: string;
  summary: string;
  description: string;
  category: string;
  priority: string;
  review_note: string | null;
  result: Record<string, unknown> | null;
  ticket_number: string | null;
  created_at: string | null;
  reviewed_at: string | null;
  executed_at: string | null;
}

interface MyTicketItem {
  id: string;
  ticket_number: string;
  summary: string;
  description: string;
  category: string;
  priority: string;
  status: string;
  approval_id: string | null;
  created_at: string | null;
}

const RAW_API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001/api"
).replace(/\/+$/, "");
const API_BASE = RAW_API_BASE.endsWith("/api") ? RAW_API_BASE : `${RAW_API_BASE}/api`;

function buildAuthInit(): RequestInit {
  if (typeof window === "undefined") {
    return {};
  }
  const token = window.localStorage.getItem(ACCESS_TOKEN_STORAGE_KEY);
  return token ? { headers: { Authorization: `Bearer ${token}` } } : {};
}

function statusBadgeClass(status: string): string {
  const s = status.toLowerCase();
  if (s === "pending") return "border-amber-700/60 bg-amber-950/60 text-amber-300";
  if (s === "executed" || s === "approved") {
    return "border-emerald-700/60 bg-emerald-950/60 text-emerald-300";
  }
  if (s === "rejected") return "border-rose-700/60 bg-rose-950/60 text-rose-300";
  return "border-sky-700/60 bg-sky-950/60 text-sky-300";
}

function formatDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

export default function MyRequestsPage() {
  const [approvals, setApprovals] = useState<MyApprovalItem[]>([]);
  const [tickets, setTickets] = useState<MyTicketItem[]>([]);
  const [filter, setFilter] = useState<"all" | "pending" | "executed" | "rejected">("all");
  const [loading, setLoading] = useState(true);
  const [needsLogin, setNeedsLogin] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isAdmin, setIsAdmin] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    setNeedsLogin(false);
    try {
      const init = buildAuthInit();
      const [apRes, tkRes, meRes] = await Promise.all([
        fetch(`${API_BASE}/approvals/mine`, init),
        fetch(`${API_BASE}/tickets/mine`, init),
        fetch(`${API_BASE}/auth/me`, init).catch(() => null),
      ]);
      if (meRes && meRes.ok) {
        const me = (await meRes.json()) as { role?: string };
        setIsAdmin(String(me.role || "").toLowerCase() === "admin");
      } else {
        setIsAdmin(false);
      }
      if (apRes.status === 401 || tkRes.status === 401) {
        setNeedsLogin(true);
        setApprovals([]);
        setTickets([]);
        return;
      }
      if (!apRes.ok || !tkRes.ok) {
        setError(`Failed to load requests (HTTP ${apRes.status} / ${tkRes.status}).`);
        return;
      }
      const apData = (await apRes.json()) as { items?: MyApprovalItem[] };
      const tkData = (await tkRes.json()) as { items?: MyTicketItem[] };
      setApprovals(Array.isArray(apData.items) ? apData.items : []);
      setTickets(Array.isArray(tkData.items) ? tkData.items : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach backend API.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const filteredApprovals = approvals.filter((item) => {
    if (filter === "all") return true;
    const s = item.status.toLowerCase();
    if (filter === "executed") return s === "executed" || s === "approved";
    return s === filter;
  });

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <div className="mx-auto max-w-5xl px-6 py-8">
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-5">
          <div>
            <h1 className="text-2xl font-semibold text-white">My Requests &amp; IT Tickets</h1>
            <p className="mt-1 text-sm text-slate-400">
              Track whether your submitted requests are pending, approved (with an ACME-xxxx ticket), or rejected.
            </p>
          </div>
          <nav className="flex flex-wrap items-center gap-2">
            <Link
              href="/chat"
              className="rounded border border-slate-700 px-3 py-1.5 text-xs hover:bg-slate-800"
            >
              Chat
            </Link>
            <Link
              href="/my-requests"
              className="rounded border border-sky-600 bg-sky-950/60 px-3 py-1.5 text-xs text-sky-200"
            >
              My Requests
            </Link>
            {isAdmin && (
              <Link
                href="/approvals"
                className="rounded border border-slate-700 px-3 py-1.5 text-xs hover:bg-slate-800"
              >
                Approvals
              </Link>
            )}
            <button
              type="button"
              onClick={() => void loadData()}
              className="rounded border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs hover:bg-slate-800"
            >
              Refresh
            </button>
          </nav>
        </header>

        {needsLogin && (
          <div className="mt-6 rounded-lg border border-amber-800/70 bg-amber-950/40 p-4 text-sm text-amber-200">
            Please sign in to view your submitted requests and tickets.{" "}
            <Link href="/" className="font-medium underline">
              Go to sign in
            </Link>
          </div>
        )}

        {error && (
          <div className="mt-6 rounded-lg border border-rose-800/70 bg-rose-950/40 p-4 text-sm text-rose-200">
            {error}
          </div>
        )}

        {!needsLogin && (
          <div className="mt-8 space-y-10">
            <section>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="text-lg font-medium text-white">Submitted Requests</h2>
                <div className="flex items-center gap-1.5">
                  {(["all", "pending", "executed", "rejected"] as const).map((tab) => (
                    <button
                      key={tab}
                      type="button"
                      onClick={() => setFilter(tab)}
                      className={`rounded border px-2.5 py-1 text-xs capitalize ${
                        filter === tab
                          ? "border-sky-500 bg-sky-950/70 text-sky-200"
                          : "border-slate-800 bg-slate-900 text-slate-400 hover:bg-slate-800"
                      }`}
                    >
                      {tab}
                    </button>
                  ))}
                </div>
              </div>

              {loading ? (
                <p className="mt-4 text-sm text-slate-400">Loading your requests...</p>
              ) : filteredApprovals.length === 0 ? (
                <p className="mt-4 rounded-lg border border-slate-800 bg-slate-900/50 p-4 text-sm text-slate-400">
                  No requests found for this filter.
                </p>
              ) : (
                <div className="mt-4 space-y-3">
                  {filteredApprovals.map((item) => (
                    <div
                      key={item.id}
                      className="rounded-lg border border-slate-800 bg-slate-900/60 p-4"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span
                            className={`rounded border px-2 py-0.5 font-medium ${statusBadgeClass(item.status)}`}
                          >
                            {item.status}
                          </span>
                          <span className="text-slate-400">{item.action_type}</span>
                          <span className="text-slate-400">
                            {item.category} &middot; {item.priority}
                          </span>
                        </div>
                        <span className="text-xs text-slate-500">
                          {formatDate(item.created_at)}
                        </span>
                      </div>

                      <p className="mt-2 text-sm font-medium text-white">{item.summary}</p>
                      {item.description && item.description !== item.summary && (
                        <p className="mt-1 text-xs text-slate-400">{item.description}</p>
                      )}

                      {item.ticket_number && (
                        <p className="mt-2 text-xs font-medium text-emerald-300">
                          Created ticket: {item.ticket_number}
                        </p>
                      )}

                      {item.review_note && (
                        <p className="mt-2 rounded border border-slate-800 bg-slate-950/60 px-3 py-1.5 text-xs text-slate-300">
                          Admin note: {item.review_note}
                        </p>
                      )}

                      {item.reviewed_at && (
                        <p className="mt-1 text-[11px] text-slate-500">
                          Reviewed: {formatDate(item.reviewed_at)}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section>
              <h2 className="text-lg font-medium text-white">My Created Tickets</h2>
              {loading ? (
                <p className="mt-4 text-sm text-slate-400">Loading your tickets...</p>
              ) : tickets.length === 0 ? (
                <p className="mt-4 rounded-lg border border-slate-800 bg-slate-900/50 p-4 text-sm text-slate-400">
                  No approved IT tickets yet.
                </p>
              ) : (
                <div className="mt-4 space-y-3">
                  {tickets.map((ticket) => (
                    <div
                      key={ticket.id}
                      className="rounded-lg border border-slate-800 bg-slate-900/60 p-4"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-sm font-semibold text-white">
                            {ticket.ticket_number}
                          </span>
                          <span
                            className={`rounded border px-2 py-0.5 text-xs font-medium ${statusBadgeClass(ticket.status)}`}
                          >
                            {ticket.status}
                          </span>
                        </div>
                        <span className="text-xs text-slate-500">
                          {formatDate(ticket.created_at)}
                        </span>
                      </div>
                      <p className="mt-2 text-sm text-slate-100">{ticket.summary}</p>
                      {ticket.description && ticket.description !== ticket.summary && (
                        <p className="mt-1 text-xs text-slate-400">{ticket.description}</p>
                      )}
                      <p className="mt-1 text-xs text-slate-400">
                        {ticket.category} &middot; {ticket.priority}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
