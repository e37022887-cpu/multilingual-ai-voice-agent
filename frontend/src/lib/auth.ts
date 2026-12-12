"use client";

import { useEffect, useSyncExternalStore } from "react";
import { type Me, api } from "./api";

// One shared answer to "am I the admin?" for the whole page, refreshed after login/logout.
let me: { data: Me | null; error: string | null } = { data: null, error: null };
let loading = false;
const listeners = new Set<() => void>();

function set(next: typeof me) {
  me = next;
  listeners.forEach((l) => l());
}

export async function refreshMe(): Promise<void> {
  loading = true;
  try {
    set({ data: await api<Me>("/api/auth/me"), error: null });
  } catch (e) {
    set({ data: me.data, error: e instanceof Error ? e.message : String(e) });
  } finally {
    loading = false;
  }
}

export async function login(password: string): Promise<void> {
  await api("/api/auth/login", { method: "POST", json: { password } });
  await refreshMe();
}

export async function logout(): Promise<void> {
  await api("/api/auth/logout", { method: "POST" });
  await refreshMe();
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};
const NONE = { data: null, error: null };

export function useMe() {
  const snap = useSyncExternalStore(subscribe, () => me, () => NONE);
  useEffect(() => {
    if (!me.data && !loading) void refreshMe();
  }, []);
  return snap;
}

/** Pages anyone may open on a public deployment. */
export const PUBLIC_PATHS = ["/test-call"];
export const isPublicPath = (path: string) => PUBLIC_PATHS.some((p) => path === p || path.startsWith(`${p}/`));
