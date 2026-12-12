"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

interface State<T> {
  path: string | null;
  data: T | null;
  error: string | null;
}

/** Fetches `path` (null = skip), optionally re-polling every `pollMs`. Keeps the previous
 *  data on screen while a new path loads, so filters don't flash empty. */
export function useApi<T>(path: string | null, pollMs?: number) {
  const [state, setState] = useState<State<T>>({ path: null, data: null, error: null });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    const run = () =>
      api<T>(path).then(
        (data) => !cancelled && setState({ path, data, error: null }),
        (e) => !cancelled && setState((s) => ({ path, data: s.data, error: e instanceof Error ? e.message : String(e) })),
      );
    run();
    const t = pollMs ? setInterval(run, pollMs) : undefined;
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, [path, pollMs, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  const setData = useCallback((data: T) => setState((s) => ({ ...s, data })), []);

  return {
    data: state.data,
    error: state.error,
    loading: path !== null && state.path !== path,
    reload,
    setData,
  };
}
