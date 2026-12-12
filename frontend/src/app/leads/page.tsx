"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Card, Empty, ErrorNote, PageHeader, TierBadge } from "@/components/ui";
import { type Lead, type Page, qs } from "@/lib/api";
import { formatBudget, formatDateTime } from "@/lib/format";
import { useApi } from "@/lib/useApi";

const TIERS = ["", "HOT", "WARM", "COLD", "DISQUALIFIED"];

export default function LeadsPage() {
  const router = useRouter();
  const [tier, setTier] = useState("");
  const { data, error, loading } = useApi<Page<Lead>>(`/api/leads${qs({ tier, limit: 200 })}`, 15000);

  return (
    <>
      <PageHeader title="Leads" subtitle="What each customer wants, how they scored, and why." />
      <ErrorNote error={error} />
      <div role="group" aria-label="Filter by tier" className="mb-4 flex flex-wrap gap-2">
        {TIERS.map((t) => (
          <button key={t || "all"} className={`btn ${tier === t ? "btn-primary" : ""}`} aria-pressed={tier === t} onClick={() => setTier(t)}>
            {t || "All"}
          </button>
        ))}
      </div>
      <Card pad={false}>
        {data?.items.length ? (
          <div className="overflow-x-auto">
            <table className="data">
              <thead>
                <tr>
                  <th>Customer</th>
                  <th>Tier</th>
                  <th>Requirement</th>
                  <th>Budget</th>
                  <th>Interest</th>
                  <th>Callback</th>
                  <th>Updated</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((l) => (
                  <tr key={l.id} className="clickable" tabIndex={0} onClick={() => router.push(`/leads/${l.id}`)}
                    onKeyDown={(e) => e.key === "Enter" && router.push(`/leads/${l.id}`)}>
                    <td>
                      <div className="font-medium">{l.customer?.name || <span className="text-muted">Unknown</span>}</div>
                      <div className="text-xs text-muted">{l.customer?.phone}</div>
                    </td>
                    <td><TierBadge tier={l.tier} score={l.score} /></td>
                    <td>{[l.requirement, l.location].filter(Boolean).join(" · ") || <span className="text-faint">—</span>}</td>
                    <td className="whitespace-nowrap">{formatBudget(l.budget_min, l.budget_max, l.budget_raw)}</td>
                    <td className="capitalize">{l.interest_level ?? <span className="text-faint">—</span>}</td>
                    <td className="whitespace-nowrap">{l.preferred_callback_time ? formatDateTime(l.preferred_callback_time) : l.callback_raw ?? <span className="text-faint">—</span>}</td>
                    <td className="whitespace-nowrap text-muted">{formatDateTime(l.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty>{loading ? "Loading…" : "No leads yet."}</Empty>
        )}
      </Card>
    </>
  );
}
