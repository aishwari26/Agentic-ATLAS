"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ACCESS_TOKEN_STORAGE_KEY } from "@/lib/chatStream";

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001/api").replace(/\/$/, "");
interface AuthUser { id: string; email: string; full_name: string; role: string; }
interface DemoOpts { employee_enabled: boolean; admin_enabled: boolean; }
type Status = "checking" | "waking" | "ready" | "error";

export default function HomePage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [demoRole, setDemoRole] = useState<"employee" | "admin" | null>(null);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [checking, setChecking] = useState(true);
  const [demoOpts, setDemoOpts] = useState<DemoOpts>({ employee_enabled: false, admin_enabled: false });
  const [status, setStatus] = useState<Status>("checking");
  const [secs, setSecs] = useState(0);

  const probe = useCallback(async (signal?: AbortSignal) => {
    setStatus("checking");
    setSecs(0);
    const t0 = Date.now();
    const slow = window.setTimeout(() => setStatus((s) => (s === "checking" ? "waking" : s)), 3500);
    const tick = window.setInterval(() => setSecs(Math.max(1, Math.floor((Date.now() - t0) / 1000))), 1000);
    try {
      const h = await fetch(`${API_BASE}/health`, { signal, cache: "no-store" });
      if (!h.ok) throw new Error(`HTTP ${h.status}`);
      setStatus("ready");
      const o = await fetch(`${API_BASE}/auth/demo-options`, { signal, cache: "no-store" });
      if (o.ok) {
        const d = (await o.json()) as DemoOpts;
        setDemoOpts({ employee_enabled: Boolean(d.employee_enabled), admin_enabled: Boolean(d.admin_enabled) });
      }
    } catch (err) {
      if (signal?.aborted || (err instanceof DOMException && err.name === "AbortError")) return;
      setStatus("error");
    } finally {
      window.clearTimeout(slow);
      window.clearInterval(tick);
    }
  }, []);

  useEffect(() => {
    const c = new AbortController();
    void probe(c.signal);
    return () => c.abort();
  }, [probe]);

  useEffect(() => {
    let off = false;
    const tok = typeof window !== "undefined" ? window.localStorage.getItem(ACCESS_TOKEN_STORAGE_KEY) : null;
    if (!tok) { setChecking(false); return; }
    fetch(`${API_BASE}/auth/me`, { headers: { Authorization: `Bearer ${tok}` } })
      .then(async (r) => {
        if (!r.ok) { window.localStorage.removeItem(ACCESS_TOKEN_STORAGE_KEY); return null; }
        return (await r.json()) as AuthUser;
      })
      .then((u) => { if (!off && u) setUser(u); })
      .catch(() => {})
      .finally(() => { if (!off) setChecking(false); });
    return () => { off = true; };
  }, []);

  async function doLogin(url: string, body: Record<string, string>) {
    const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data?.access_token) {
      setError(data?.error?.message || data?.detail || `Sign-in failed (HTTP ${res.status})`);
      return;
    }
    window.localStorage.setItem(ACCESS_TOKEN_STORAGE_KEY, data.access_token);
    router.push("/chat");
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault(); setError(null); setSubmitting(true);
    try { await doLogin(`${API_BASE}/auth/login`, { email: email.trim(), password }); }
    catch { setError("Backend may be waking (~30-60s on Render Free). Try again shortly."); }
    finally { setSubmitting(false); }
  }

  async function onDemo(role: "employee" | "admin") {
    setError(null); setDemoRole(role);
    try { await doLogin(`${API_BASE}/auth/demo-login`, { role }); }
    catch { setError("Backend is still waking (~30-60s). Retry or open /replay."); }
    finally { setDemoRole(null); }
  }

  const busy = submitting || demoRole !== null;
  const hasDemo = demoOpts.employee_enabled || demoOpts.admin_enabled;

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4 py-8 text-slate-900">
      <div className="w-full max-w-sm rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="mb-4">
          <h1 className="text-lg font-bold tracking-tight">ATLAS</h1>
          <p className="mt-1 text-xs text-slate-500">Acme Corp Enterprise Knowledge Assistant</p>
        </div>
        {status === "waking" && (
          <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs text-amber-900">
            <div className="flex items-center gap-2 font-medium">
              <span className="h-2.5 w-2.5 animate-spin rounded-full border-2 border-amber-600 border-t-transparent" />
              <span>Waking free-tier backend (~30-60s)... {secs}s</span>
            </div>
            <p className="mt-1 text-[11px]">
              Render Free sleeps after 15 min idle. You can{" "}
              <Link href="/replay" className="font-semibold underline">open /replay</Link> right away.
            </p>
          </div>
        )}
        {status === "error" && (
          <div className="mb-4 flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
            <span>Backend did not respond yet.</span>
            <button type="button" onClick={() => void probe()} className="font-semibold text-slate-900 underline">Retry</button>
          </div>
        )}
        {checking ? (
          <div className="py-6 text-center text-xs text-slate-500">Checking session...</div>
        ) : user ? (
          <div className="space-y-3">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
              <div className="font-semibold">{user.full_name}</div>
              <div className="text-slate-500">{user.email}</div>
              <span className="mt-1 inline-block rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-medium uppercase text-slate-700">{user.role}</span>
            </div>
            <Link href="/chat" className="block w-full rounded-lg bg-slate-900 px-4 py-2 text-center text-sm font-medium text-white hover:bg-slate-800">Continue to Chat</Link>
            <button type="button" onClick={() => { window.localStorage.removeItem(ACCESS_TOKEN_STORAGE_KEY); setUser(null); setEmail(""); setPassword(""); setError(null); }} className="w-full rounded-lg border border-slate-200 px-4 py-2 text-xs font-medium text-slate-600 hover:bg-slate-50">Sign out</button>
          </div>
        ) : (
          <div className="space-y-4">
            {hasDemo && (
              <div className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">One-Click Demo Access</div>
                {demoOpts.employee_enabled && (
                  <button type="button" disabled={busy} onClick={() => void onDemo("employee")} className="w-full rounded-lg bg-slate-900 px-3 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-60">
                    {demoRole === "employee" ? "Signing in..." : "Try Demo · Employee"}
                  </button>
                )}
                {demoOpts.admin_enabled && (
                  <button type="button" disabled={busy} onClick={() => void onDemo("admin")} className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-60">
                    {demoRole === "admin" ? "Signing in..." : "Try Demo · Admin"}
                  </button>
                )}
                <p className="text-[10px] text-slate-500">Cached answers are unlimited; fresh AI queries are capped at 5/day per IP.</p>
              </div>
            )}
            <form onSubmit={onSubmit} className="space-y-3">
              <div>
                <label htmlFor="email" className="mb-1 block text-xs font-medium text-slate-700">Email</label>
                <input id="email" type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="employee1@acme-demo.com" className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-slate-500" />
              </div>
              <div>
                <label htmlFor="password" className="mb-1 block text-xs font-medium text-slate-700">Password</label>
                <input id="password" type="password" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-slate-500" />
              </div>
              {error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">{error}</div>}
              <button type="submit" disabled={busy} className="w-full rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60">{submitting ? "Signing in..." : "Sign in"}</button>
            </form>
          </div>
        )}
        <div className="mt-5 border-t border-slate-100 pt-3 text-center">
          <Link href="/replay" className="text-xs font-medium text-slate-600 hover:text-slate-900 hover:underline">View instant recorded walkthrough (/replay) →</Link>
        </div>
      </div>
    </main>
  );
}
