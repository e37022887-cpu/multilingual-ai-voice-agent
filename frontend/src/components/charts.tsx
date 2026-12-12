"use client";

import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

// Categorical slots in fixed order (validated palette). Colors follow the entity.
export const SERIES = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)", "var(--s6)"];

const AXIS = { stroke: "var(--line-strong)", tick: { fill: "var(--muted)", fontSize: 12 }, tickLine: false };

interface TipProps {
  active?: boolean;
  payload?: readonly { dataKey?: unknown; name?: unknown; value?: unknown; color?: string }[];
  label?: unknown;
}

function TipBox({ active, payload, label: l }: TipProps) {
  if (!active || !payload?.length) return null;
  const rows = payload.filter((p) => Number(p.value) > 0);
  return (
    <div className="card px-3 py-2 text-xs shadow-lg">
      <div className="mb-1 font-semibold">{String(l)}</div>
      {(rows.length ? rows : payload).map((p) => (
        <div key={String(p.dataKey)} className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-muted">
            {payload.length > 1 && <span className="inline-block h-2 w-2 rounded-sm" style={{ background: p.color }} />}
            {String(p.name)}
          </span>
          <span className="tabular font-medium">{String(p.value)}</span>
        </div>
      ))}
    </div>
  );
}

/** A table view of the chart's data, for accessibility and exact numbers. */
export function TableToggle({ columns, rows }: { columns: string[]; rows: (string | number)[][] }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-2">
      <button className="text-xs text-accent hover:underline" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? "Hide table" : "Show as table"}
      </button>
      {open && (
        <div className="mt-2 max-h-64 overflow-auto rounded-lg border border-line">
          <table className="data tabular">
            <thead>
              <tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>{r.map((v, j) => <td key={j}>{v}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function StackedBars({
  data,
  series,
  xKey,
  xFormat,
  height = 260,
}: {
  data: Record<string, number | string>[];
  series: { key: string; name: string }[];
  xKey: string;
  xFormat?: (v: string) => string;
  height?: number;
}) {
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -18 }} barCategoryGap="22%">
          <CartesianGrid vertical={false} stroke="var(--line)" />
          <XAxis dataKey={xKey} {...AXIS} tickFormatter={xFormat} minTickGap={12} />
          <YAxis {...AXIS} axisLine={false} allowDecimals={false} width={44} />
          <Tooltip content={(p) => <TipBox active={p.active} payload={p.payload} label={xFormat ? xFormat(String(p.label)) : p.label} />} cursor={{ fill: "var(--surface-2)" }} />
          <Legend itemSorter={null} iconType="square" iconSize={10} wrapperStyle={{ fontSize: 12, color: "var(--muted)", paddingTop: 8 }} />
          {series.map((s, i) => (
            <Bar key={s.key} dataKey={s.key} name={s.name} stackId="a" fill={SERIES[i % SERIES.length]} stroke="var(--surface)" strokeWidth={2} maxBarSize={36} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Horizontal bars for one measure across categories (one series: no legend, labelled ends). */
export function HBars({ data, color = SERIES[0], emptyText = "No data yet" }: { data: { name: string; value: number }[]; color?: string; emptyText?: string }) {
  if (!data.length) return <div className="py-8 text-center text-sm text-muted">{emptyText}</div>;
  const height = data.length * 34 + 16;
  return (
    <div style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={{ top: 0, right: 36, bottom: 0, left: 0 }} barCategoryGap={8}>
          <XAxis type="number" hide allowDecimals={false} />
          <YAxis type="category" dataKey="name" width={130} {...AXIS} axisLine={false} />
          <Tooltip content={(p) => <TipBox active={p.active} payload={p.payload} label={p.label} />} cursor={{ fill: "var(--surface-2)" }} />
          <Bar dataKey="value" name="Calls" fill={color} radius={[0, 4, 4, 0]} maxBarSize={20}
            label={{ position: "right", fill: "var(--ink)", fontSize: 12 }} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
