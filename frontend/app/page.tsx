"use client";

import { FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { ACCESS_TOKEN_STORAGE_KEY } from "@/lib/chatStream";

const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001/api"
).replace(/\/$/, "");

interface AuthUser {
  id: string;
  email: string;
  full_name: string;
  role: string;
}

export default function HomePage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [existingUser, setExistingUser] = useState<AuthUser | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);

  useEffect(() => {
    let cancelled = false;
    const token =
      typeof window !== "undefined"
        ? window.localStorage.getItem(ACCESS_TOKEN_STORAGE_KEY)
        : null;

    if (!token) {
      setCheckingSession(false);
      return;
    }

    fetch(`${API_BASE_URL}/auth/me`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then(async (res) => {
        if (!res.ok) {
          window.localStorage.removeItem(ACCESS_TOKEN_STORAGE_KEY);
          return null;
        }
        return (await res.json()) as AuthUser;
      })
      .then((user) => {
        if (!cancelled && user) setExistingUser(user);
      })
      .catch(() => {
        // Keep login form usable if backend is temporarily unreachable.
      })
      .finally(() => {
        if (!cancelled) setCheckingSession(false);
      });

    return () => {
      cancelled = true;
    };
  }, []);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setIsSubmitting(true);

    try {
      const res = await fetch(`${API_BASE_URL}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), password }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const message =
          data?.error?.message ||
          data?.detail ||
          `Login failed (HTTP ${res.status})`;
        setError(message);
        return;
      }

      if (!data?.access_token) {
        setError("Login response did not include an access token.");
        return;
      }

      window.localStorage.setItem(ACCESS_TOKEN_STORAGE_KEY, data.access_token);
      router.push("/chat");
    } catch {
      setError("Could not reach the ATLAS backend on port 8001.");
    } finally {
      setIsSubmitting(false);
    }
  }

  function handleSignOut() {
    window.localStorage.removeItem(ACCESS_TOKEN_STORAGE_KEY);
    setExistingUser(null);
    setEmail("");
    setPassword("");
    setError(null);
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4 text-slate-900">
      <div className="w-full max-w-sm rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="mb-5">
          <h1 className="text-lg font-bold tracking-tight">ATLAS</h1>
          <p className="mt-1 text-xs text-slate-500">
            Acme Corp Enterprise Knowledge Assistant
          </p>
        </div>

        {checkingSession ? (
          <p className="text-xs text-slate-500">Checking session...</p>
        ) : existingUser ? (
          <div className="space-y-4">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
              <p className="font-semibold text-slate-800">
                Signed in as {existingUser.full_name}
              </p>
              <p className="mt-0.5 text-slate-500">
                {existingUser.email} ({existingUser.role})
              </p>
            </div>
            <div className="flex gap-2">
              <Link
                href="/chat"
                className="flex-1 rounded-lg bg-slate-900 px-3 py-2 text-center text-sm font-medium text-white hover:bg-slate-800"
              >
                Open Chat
              </Link>
              <button
                type="button"
                onClick={handleSignOut}
                className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
              >
                Sign out
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label
                htmlFor="email"
                className="mb-1 block text-xs font-medium text-slate-700"
              >
                Email
              </label>
              <input
                id="email"
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="employee1@acme-demo.com"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
              />
            </div>

            <div>
              <label
                htmlFor="password"
                className="mb-1 block text-xs font-medium text-slate-700"
              >
                Password
              </label>
              <input
                id="password"
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter password"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
              />
            </div>

            {error && (
              <p className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
                {error}
              </p>
            )}

            <button
              type="submit"
              disabled={isSubmitting}
              className="w-full rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isSubmitting ? "Signing in..." : "Sign in"}
            </button>
          </form>
        )}
      </div>
    </main>
  );
}
