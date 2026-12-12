"use client";

import Link from "next/link";
import { useCallback, useMemo, useState } from "react";
import { CallsTable } from "@/components/CallsTable";
import { HBars, SERIES, StackedBars, TableToggle } from "@/components/charts";
import { LiveFeed } from "@/components/LiveFeed";
import { Card, Empty, ErrorNote, PageHeader, Stat } from "@/components/ui";
import type { Call, Overview, Page, TimeseriesRow } from "@/lib/api";
import { FAILURE_LABEL, LANG_LABEL, OUTCOME_LABEL, formatDuration, formatMs, label, pct } from "@/lib/format";
import { useApi } from "@/lib/useApi";

// Outcome groups for the stacked chart, in fixed slot order.
const GROUPS = [
  { key: "qualified", name: "Qualified" },
  { key: "callback", name: "Callback" },
  { key: "nurture", name: "Nurture" },
  { key: "not_qualified", name: "Not qualified" },
  { key: "failed", name: "Failed" }, // slot 5 (magenta): never the green slot
  { key: "escalated", name: "Escalated" },
];

function groupOf(key: string): string | null {
  if (key === "date" || key === "total") return null;
  if (key === "qualified" || key === "nurture" || key === "escalated") return key;
  if (key === "callback_scheduled") return "callback";
  if (key === "unqualified" || key === "not_interested") return "not_qualified";
  if (key.startsWith("failed") || key === "dropped") return "failed";
  return null; // in progress / queued
}

const RANGES = [7, 30, 90];

export default function OverviewPage() {
  const [days, setDays] = useState(30);
  const overview = useApi<Overview>(`/api/analytics/overview?days=${days}`, 30000);
  const series = useApi<TimeseriesRow[]>(`/api/analytics/timeseries?days=${Math.min(days, 30)}`, 30000);
  const recent = useApi<Page<Call>>("/api/calls?limit=8", 30000);

  const refresh = useCallback(() => {
    overview.reload();
    series.reload();
    recent.reload();
  }, [overview, series, recent]);

  const daily = useMemo(
    () =>
      (series.data ?? []).map((row) => {
        const out: Record<string, number | string> = { date: row.date };
        for (const g of GROUPS) out[g.key] = 0;
        for (const [k, v] of Object.entries(row)) {
          const g = groupOf(k);
          if (g) out[g] = (out[g] as number) + Number(v);
        }
        return out;
      }),
    [series.data],
  );

  const o = overview.data;
  const toBars = (rec: Record<string, number> | undefined, map: Record<string, string>) =>
    Object.entries(rec ?? {})
      .sort((a, b) => b[1] - a[1])
      .map(([k, v]) => ({ name: label(map, k), value: v }));
  const tierOrder = ["HOT", "WARM", "COLD", "DISQUALIFIED"];
  const tiers = tierOrder.filter((t) => o?.lead_tiers[t]).map((t) => ({ name: t, value: o!.lead_tiers[t] }));
  const dayLabel = (d: string) => new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" });

  return (
    <>
      <PageHeader
        title="Overview"
        subtitle="How the agent is doing: call outcomes, languages, and lead quality."
        actions={
          <div role="group" aria-label="Time range" className="flex rounded-lg border border-line-strong p-0.5">
            {RANGES.map((r) => (
              <button
                key={r}
                onClick={() => setDays(r)}
                aria-pressed={days === r}
                className={`rounded-md px-3 py-1 text-sm ${days === r ? "bg-accent text-white" : "text-muted hover:text-ink"}`}
              >
                {r} days
              </button>
            ))}
          </div>
        }
      />
      <ErrorNote error={overview.error} />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        <Stat label="Calls" value={o?.total_calls ?? "—"} hint={o ? `${o.completed} completed · ${o.failed} failed` : " "} />
        <Stat label="Qualification rate" value={o ? pct(o.qualification_rate) : "—"} hint="of finished calls" />
        <Stat label="Avg duration" value={o ? formatDuration(o.avg_duration_s) : "—"} hint=" " />
        <Stat label="Avg response time" value={o ? formatMs(o.avg_response_latency_ms) : "—"} hint="caller stops → agent replies" />
        <Stat label="Switched language" value={o?.calls_with_language_switch ?? "—"} hint="calls" />
        <Stat label="Live now" value={o?.in_progress ?? "—"} hint={o ? `${o.total_interruptions} interruptions total` : " "} />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card title="Calls per day by result" className="xl:col-span-2">
          {daily.some((d) => GROUPS.some((g) => Number(d[g.key]) > 0)) ? (
            <>
              <StackedBars data={daily} series={GROUPS} xKey="date" xFormat={dayLabel} />
              <TableToggle
                columns={["Date", ...GROUPS.map((g) => g.name)]}
                rows={daily.filter((d) => GROUPS.some((g) => Number(d[g.key]) > 0)).map((d) => [dayLabel(String(d.date)), ...GROUPS.map((g) => d[g.key])])}
              />
            </>
          ) : (
            <Empty>No finished calls in this period.</Empty>
          )}
        </Card>
        <Card title="Live activity">
          <LiveFeed onActivity={refresh} />
        </Card>
      </div>

      <div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Card title="Outcomes">
          <HBars data={toBars(o?.outcomes, OUTCOME_LABEL)} color={SERIES[0]} />
        </Card>
        <Card title="Why calls didn’t convert">
          <HBars data={toBars(o?.failure_reasons, FAILURE_LABEL)} color={SERIES[1]} emptyText="No failed calls" />
        </Card>
        <Card title="Languages spoken">
          <HBars data={toBars(o?.languages, LANG_LABEL)} color={SERIES[2]} />
        </Card>
        <Card title="Lead tiers">
          <HBars data={tiers} color={SERIES[0]} emptyText="No scored leads yet" />
        </Card>
      </div>

      <Card
        title="Recent calls"
        className="mt-4"
        pad={false}
        actions={<Link href="/calls" className="text-sm text-accent hover:underline">All calls →</Link>}
      >
        {recent.data?.items.length ? (
          <CallsTable calls={recent.data.items} compact />
        ) : (
          <Empty>
            No calls yet. <Link href="/test-call" className="text-accent hover:underline">Make a test call</Link>.
          </Empty>
        )}
      </Card>
    </>
  );
}
