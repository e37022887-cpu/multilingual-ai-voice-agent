"use client";

import { useRouter } from "next/navigation";
import type { Call } from "@/lib/api";
import { formatDateTime, formatDuration, shortId } from "@/lib/format";
import { LangChips, StatusBadge, TierBadge } from "./ui";

export function CallsTable({ calls, compact = false }: { calls: Call[]; compact?: boolean }) {
  const router = useRouter();
  return (
    <div className="overflow-x-auto">
      <table className="data">
        <thead>
          <tr>
            <th>When</th>
            <th>Customer</th>
            <th>Result</th>
            <th>Lead</th>
            {!compact && <th>Direction</th>}
            <th>Languages</th>
            <th className="text-right">Duration</th>
            {!compact && <th className="text-right">Interrupts</th>}
          </tr>
        </thead>
        <tbody>
          {calls.map((c) => (
            <tr
              key={c.id}
              className="clickable"
              tabIndex={0}
              onClick={() => router.push(`/calls/${c.id}`)}
              onKeyDown={(e) => e.key === "Enter" && router.push(`/calls/${c.id}`)}
            >
              <td className="whitespace-nowrap">{formatDateTime(c.started_at ?? c.created_at)}</td>
              <td>
                <div className="font-medium">{c.customer_name || <span className="text-muted">Unknown</span>}</div>
                <div className="text-xs text-muted">{c.customer_phone || shortId(c.id)}</div>
              </td>
              <td><StatusBadge status={c.status} outcome={c.outcome} failure={c.failure_reason} /></td>
              <td><TierBadge tier={c.lead_tier} score={c.lead_score} /></td>
              {!compact && <td className="capitalize text-muted">{c.direction} · {c.channel}</td>}
              <td><LangChips langs={c.languages_used} /></td>
              <td className="tabular text-right">{formatDuration(c.duration_s)}</td>
              {!compact && <td className="tabular text-right">{c.interruptions}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
