"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { wsUrl } from "@/lib/api";
import { FAILURE_LABEL, OUTCOME_LABEL, label, shortId } from "@/lib/format";

interface LiveEvent {
  id: number;
  at: string;
  type: string;
  call_id?: string;
  text: string;
}

function describe(e: Record<string, unknown>): string | null {
  switch (e.type) {
    case "call_started":
      return "Call started";
    case "transcript":
      return `${e.speaker === "agent" ? "Agent" : "Caller"}: ${e.text}`;
    case "lead_update": {
      const q = e.qualification as { score?: number; tier?: string } | undefined;
      return q ? `Lead scored ${q.score} (${q.tier})` : "Lead updated";
    }
    case "call_ended":
      return `Call ended: ${e.failure_reason ? label(FAILURE_LABEL, String(e.failure_reason)) : label(OUTCOME_LABEL, (e.outcome as string) ?? e.status as string)}`;
    case "call_summary":
      return "Summary ready";
    case "barge_in":
      return `Caller interrupted${e.heard ? ` after “${String(e.heard).slice(0, 40)}”` : ""}`;
    case "call_event": {
      const ev = String(e.event);
      if (["contradiction", "clarification_resolved", "clarification_unresolved", "language_switch", "requirement_change", "off_topic", "silence_reprompt", "retry", "llm_timeout", "stt_error", "tts_error"].includes(ev)) {
        return ev.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
      }
      return null;
    }
    default:
      return null;
  }
}

/** Live events from /ws/live. Calls `onActivity` when something changes the numbers. */
export function LiveFeed({ onActivity, max = 40 }: { onActivity?: () => void; max?: number }) {
  const [events, setEvents] = useState<LiveEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const seq = useRef(0);
  const onActivityRef = useRef(onActivity);
  useEffect(() => {
    onActivityRef.current = onActivity;
  }, [onActivity]);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const connect = () => {
      ws = new WebSocket(wsUrl("/ws/live"));
      ws.onopen = () => setConnected(true);
      ws.onclose = () => {
        setConnected(false);
        if (!stopped) retry = setTimeout(connect, 3000);
      };
      ws.onmessage = (m) => {
        const e = JSON.parse(m.data);
        const text = describe(e);
        if (e.type === "call_ended" || e.type === "call_started" || e.type === "call_summary") onActivityRef.current?.();
        if (!text) return;
        const at = new Date().toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", second: "2-digit" });
        setEvents((prev) => [{ id: ++seq.current, at, type: e.type, call_id: e.call_id, text }, ...prev].slice(0, max));
      };
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(retry);
      ws?.close();
    };
  }, [max]);

  return (
    <div>
      <div className="mb-2 flex items-center gap-1.5 text-xs text-muted" aria-live="polite">
        <span className={connected ? "text-good-ink" : "text-faint"}>●</span>
        {connected ? "Listening for live calls" : "Connecting…"}
      </div>
      {events.length === 0 ? (
        <p className="py-6 text-center text-sm text-muted">
          Nothing yet. Start a <Link href="/test-call" className="text-accent hover:underline">test call</Link> and watch it here.
        </p>
      ) : (
        <ol className="max-h-[420px] space-y-1 overflow-auto text-sm">
          {events.map((e) => (
            <li key={e.id} className="flex gap-2 rounded-md px-1 py-1 hover:bg-surface-2">
              <span className="tabular shrink-0 text-xs leading-5 text-faint">{e.at}</span>
              <span className="min-w-0 flex-1 break-words">{e.text}</span>
              {e.call_id && (
                <Link href={`/calls/${e.call_id}`} className="shrink-0 text-xs leading-5 text-accent hover:underline">
                  {shortId(e.call_id)}
                </Link>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
