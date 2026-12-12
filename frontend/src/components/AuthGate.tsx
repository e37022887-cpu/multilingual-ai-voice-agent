"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { type FormEvent, type ReactNode, useState } from "react";
import { isPublicPath, login, useMe } from "@/lib/auth";

/** On a public deployment (ADMIN_PASSWORD set on the backend), dashboard pages need the admin
 *  password; the Test call page stays open to everyone. */
export function AuthGate({ children }: { children: ReactNode }) {
  const path = usePathname();
  const { data, error } = useMe();
  if (isPublicPath(path)) return children;
  if (!data && !error) return <div className="py-20 text-center text-sm text-muted">Loading…</div>;
  if (!data || !data.login_required || data.admin) return children; // backend offline: pages show their own error
  return <Login />;
}

function Login() {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(password);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto mt-10 grid max-w-3xl gap-4 md:grid-cols-2">
      <section className="rounded-xl border border-line bg-surface p-6">
        <h1 className="text-lg font-semibold">Talk to the AI sales agent</h1>
        <p className="mt-2 text-sm leading-relaxed text-muted">
          Call our property assistant from your browser in English, Hindi or Hinglish. Tell it what home you’re
          looking for, change your mind, interrupt it: it keeps up.
        </p>
        <Link href="/test-call" className="btn btn-primary mt-5 px-5 py-2.5 text-base">
          <span aria-hidden>☏</span> Start a test call
        </Link>
        <p className="mt-3 text-xs text-faint">Works best in Chrome or Edge, with headphones.</p>
      </section>
      <form onSubmit={submit} className="rounded-xl border border-line bg-surface p-6">
        <h2 className="text-lg font-semibold">Admin sign-in</h2>
        <p className="mt-2 text-sm text-muted">The dashboard, calls, leads and recordings are private.</p>
        <label className="mt-4 flex flex-col gap-1 text-sm">
          <span className="font-medium">Password</span>
          <input className="input" type="password" autoComplete="current-password" value={password}
            onChange={(e) => setPassword(e.target.value)} />
        </label>
        {error && <p role="alert" className="mt-2 text-sm text-critical-ink">{error}</p>}
        <button className="btn mt-4" disabled={busy || !password}>{busy ? "Signing in…" : "Sign in"}</button>
      </form>
    </div>
  );
}
