"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { ACCESS_TOKEN_STORAGE_KEY } from "@/lib/chatStream";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001/api"
).replace(/\/+$/, "");

interface ApprovalItem {
  id: string;
  requested_by_user: string;
  requested_by_email: string | null;
  action_type: string;
  action_payload: Record<string, unknown>;
  risk_level: string;
  reason: string;
  status: string;
  reviewed_by_email: string | null;
  review_note: string | null;
  result: Record<string, unknown> | null;
  created_at: string;
  reviewed_at: string | null;
  executed_at: string | null;
}

interface TicketItem {
  id: string;
  ticket_number: string;
  requester_email: string | null;
  summary: string;
  description: string;
  category: string;
  priority: string;
  status: string;
  approval_id: string;
  created_at: string;
}

function authHeaders(): Record<string, string> {
  if (typeof window === "undefined") return {};
  const token = window.localStorage.getItem(ACCESS_TOKEN_STORAGE_KEY);
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function statusBadgeClass(status: string): string {
  switch (status) {
    case "executed":
    case "approved":
    case "resolved":
      return "border-emerald-500/40 bg-emerald-500/10 text-emerald-300";
    case "pending":
    case "in_progress":
      return "border-amber-500/40 bg-amber-500/10 text-amber-300";
    case "rejected":
    case "failed":
      return "border-rose-500/40 bg-rose-500/10 text-rose-300";
    default:
      return "border-slate-600 bg-slate-800/70 text-slate-300";
  }
}

export default function ApprovalsPage() {
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [tickets, setTickets] = useState<TicketItem[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [userRole, setUserRole] = useState<string>("employee");
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});

  const [summary, setSummary] = useState<string>("");
  const [description, setDescription] = useState<string>("");
  const [category, setCategory] = useState<string>("vpn");
  const [priority, setPriority] = useState<string>("medium");
  const [submitting, setSubmitting] = useState<boolean>(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const headers = authHeaders();
      const meRes = await fetch(`${API_BASE}/auth/me`, { headers });
      if (meRes.ok) {
        const me = await meRes.json();
        setUserRole(String(me.role || "employee").toLowerCase());
      }
      const query = statusFilter === "all" ? "" : `?status=${encodeURIComponent(statusFilter)}`;
      const [appRes, tktRes] = await Promise.all([
        fetch(`${API_BASE}/approvals${query}`, { headers }),
        fetch(`${API_BASE}/tickets`, { headers }),
      ]);
      if (appRes.status === 401 || tktRes.status === 401) {
        setError("Please sign in on the home page to view approvals and tickets.");
        return;
      }
      if (!appRes.ok) {
        throw new Error(`Failed to load approvals (HTTP ${appRes.status})`);
      }
      if (!tktRes.ok) {
        throw new Error(`Failed to load tickets (HTTP ${tktRes.status})`);
      }
      setApprovals((await appRes.json()) as ApprovalItem[]);
      setTickets((await tktRes.json()) as TicketItem[]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load approval data.");
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  async function handlePropose(e: FormEvent) {
    e.preventDefault();
    if (!summary.trim() || !description.trim()) return;
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${API_BASE}/tickets/propose`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({
          summary: summary.trim(),
          description: description.trim(),
          category,
          priority,
          reason: "Proposed from /approvals HITL queue for admin review.",
        }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `Proposal failed (HTTP ${res.status})`);
      }
      setSummary("");
      setDescription("");
      setNotice("Ticket proposal submitted and queued for approval.");
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to propose ticket.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDecision(id: string, decision: "approve" | "reject") {
    setBusyId(id);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`${API_BASE}/approvals/${id}/${decision}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ review_note: (notes[id] || "").trim() || null }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `Decision failed (HTTP ${res.status})`);
      }
      const updated = (await res.json()) as ApprovalItem;
      const ticketNo = updated.result?.ticket_number;
      setNotice(
        decision === "approve" && ticketNo
          ? `Approved and created ticket ${String(ticketNo)}.`
          : `Approval marked as ${updated.status}.`
      );
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="min-h-screen bg-[#050811] text-slate-100">
      <div className="mx-auto max-w-6xl px-6 py-8">
        <header className="mb-8 flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-5">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-white">
              Approvals &amp; IT Tickets (HITL)
            </h1>
            <p className="mt-1 text-sm text-slate-400">
              Human-in-the-loop review queue. Approving a ticket proposal creates a mock ACME-xxxx ticket.
            </p>
          </div>
          <nav className="flex flex-wrap items-center gap-2 text-xs">
            <Link href="/my-requests" className="rounded border border-slate-700 px-3 py-1.5 hover:bg-slate-800">
              My Requests
            </Link>
            <Link href="/chat" className="rounded border border-slate-700 px-3 py-1.5 hover:bg-slate-800">
              Chat
            </Link>
            <Link href="/traces" className="rounded border border-slate-700 px-3 py-1.5 hover:bg-slate-800">
              Traces
            </Link>
            <Link href="/security" className="rounded border border-slate-700 px-3 py-1.5 hover:bg-slate-800">
              Security
            </Link>
            <Link href="/evals" className="rounded border border-slate-700 px-3 py-1.5 hover:bg-slate-800">
              Evals
            </Link>
            <Link href="/costs" className="rounded border border-slate-700 px-3 py-1.5 hover:bg-slate-800">
              Costs
            </Link>
          </nav>
        </header>

        {error && (
          <div className="mb-5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
            {error}
          </div>
        )}
        {notice && (
          <div className="mb-5 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">
            {notice}
          </div>
        )}

        {userRole === "admin" && (
          <section className="mb-8 rounded-xl border border-slate-800 bg-slate-900/50 p-5">
            <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-slate-300">
              Propose IT Ticket (Queues Pending Approval)
            </h2>
            <form onSubmit={handlePropose} className="grid gap-3 md:grid-cols-4">
              <input
                type="text"
                required
                minLength={4}
                placeholder="Summary (e.g. VPN disconnects every 5 minutes)"
                value={summary}
                onChange={(e) => setSummary(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 placeholder-slate-500 md:col-span-2"
              />
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
              >
                <option value="vpn">vpn</option>
                <option value="password">password</option>
                <option value="laptop">laptop</option>
                <option value="software">software</option>
                <option value="access">access</option>
                <option value="other">other</option>
              </select>
              <select
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
              >
                <option value="low">low</option>
                <option value="medium">medium</option>
                <option value="high">high</option>
              </select>
              <input
                type="text"
                required
                minLength={4}
                placeholder="Description / troubleshooting context"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 placeholder-slate-500 md:col-span-3"
              />
              <button
                type="submit"
                disabled={submitting}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                {submitting ? "Submitting..." : "Queue Proposal"}
              </button>
            </form>
          </section>
        )}

        <div className="grid gap-8 lg:grid-cols-3">
          <section className="lg:col-span-2">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold text-white">Approval Queue</h2>
              <div className="flex items-center gap-1.5 text-xs">
                {["all", "pending", "executed", "rejected"].map((st) => (
                  <button
                    key={st}
                    type="button"
                    onClick={() => setStatusFilter(st)}
                    className={`rounded-md border px-2.5 py-1 capitalize ${
                      statusFilter === st
                        ? "border-indigo-500/60 bg-indigo-500/20 text-indigo-200"
                        : "border-slate-700 bg-slate-900 text-slate-400 hover:bg-slate-800"
                    }`}
                  >
                    {st}
                  </button>
                ))}
              </div>
            </div>

            {loading ? (
              <p className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-sm text-slate-400">
                Loading approval queue...
              </p>
            ) : approvals.length === 0 ? (
              <p className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-sm text-slate-400">
                No approval requests found for this filter.
              </p>
            ) : (
              <div className="space-y-3">
                {approvals.map((item) => {
                  const ticketNumber = item.result?.ticket_number
                    ? String(item.result.ticket_number)
                    : null;
                  const payloadSummary = String(item.action_payload?.summary || item.reason);
                  const payloadCategory = String(item.action_payload?.category || "other");
                  const payloadPriority = String(item.action_payload?.priority || "medium");
                  return (
                    <div
                      key={item.id}
                      className="rounded-xl border border-slate-800 bg-slate-900/50 p-4"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium uppercase ${statusBadgeClass(item.status)}`}
                          >
                            {item.status}
                          </span>
                          <span className="font-mono text-xs text-slate-300">
                            {item.action_type}
                          </span>
                          <span className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-400">
                            {payloadCategory} · {payloadPriority}
                          </span>
                        </div>
                        <span className="text-[11px] text-slate-500">
                          {new Date(item.created_at).toLocaleString()}
                        </span>
                      </div>

                      <p className="mt-2 text-sm font-medium text-white">{payloadSummary}</p>
                      <p className="mt-1 text-xs text-slate-400">
                        Requested by: {item.requested_by_email || item.requested_by_user}
                      </p>

                      {ticketNumber && (
                        <p className="mt-2 font-mono text-xs text-emerald-300">
                          Created ticket: {ticketNumber}
                        </p>
                      )}
                      {item.review_note && (
                        <p className="mt-1 text-xs text-slate-400">
                          Note: {item.review_note}
                        </p>
                      )}

                      {userRole === "admin" && item.status === "pending" && (
                        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-800 pt-3">
                          <input
                            type="text"
                            placeholder="Optional review note"
                            value={notes[item.id] || ""}
                            onChange={(e) =>
                              setNotes((prev) => ({ ...prev, [item.id]: e.target.value }))
                            }
                            className="min-w-[180px] flex-1 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500"
                          />
                          <button
                            type="button"
                            disabled={busyId === item.id}
                            onClick={() => void handleDecision(item.id, "approve")}
                            className="rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                          >
                            Approve &amp; Create Ticket
                          </button>
                          <button
                            type="button"
                            disabled={busyId === item.id}
                            onClick={() => void handleDecision(item.id, "reject")}
                            className="rounded-md border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20 disabled:opacity-50"
                          >
                            Reject
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <section>
            <h2 className="mb-3 text-base font-semibold text-white">Created Tickets</h2>
            {tickets.length === 0 ? (
              <p className="rounded-xl border border-slate-800 bg-slate-900/40 p-5 text-sm text-slate-400">
                No tickets created yet. Approve a pending proposal to generate ACME-1001.
              </p>
            ) : (
              <div className="space-y-3">
                {tickets.map((t) => (
                  <div
                    key={t.id}
                    className="rounded-xl border border-slate-800 bg-slate-900/50 p-4"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-sm font-semibold text-emerald-300">
                        {t.ticket_number}
                      </span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] uppercase ${statusBadgeClass(t.status)}`}
                      >
                        {t.status}
                      </span>
                    </div>
                    <p className="mt-1.5 text-sm text-slate-100">{t.summary}</p>
                    <p className="mt-1 font-mono text-[11px] text-slate-400">
                      {t.category} · {t.priority}
                    </p>
                    <p className="mt-1 text-[11px] text-slate-500">
                      {new Date(t.created_at).toLocaleString()}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
