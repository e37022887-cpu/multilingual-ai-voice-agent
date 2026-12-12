"use client";

import { useState } from "react";
import { CallsTable } from "@/components/CallsTable";
import { Card, Empty, ErrorNote, PageHeader } from "@/components/ui";
import { type Call, type Page, qs } from "@/lib/api";
import { FAILURE_LABEL, LANG_LABEL, OUTCOME_LABEL } from "@/lib/format";
import { useApi } from "@/lib/useApi";

const PAGE = 25;

function Select({ label, value, onChange, options }: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: Record<string, string>;
}) {
  return (
    <label className="flex flex-col gap-1 text-xs text-muted">
      {label}
      <select className="input" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">All</option>
        {Object.entries(options).map(([k, v]) => (
          <option key={k} value={k}>{v}</option>
        ))}
      </select>
    </label>
  );
}

export default function CallsPage() {
  const [f, setF] = useState({ status: "", outcome: "", failure_reason: "", language: "", direction: "" });
  const [offset, setOffset] = useState(0);
  const set = (k: keyof typeof f) => (v: string) => {
    setF({ ...f, [k]: v });
    setOffset(0);
  };
  const { data, error, loading } = useApi<Page<Call>>(`/api/calls${qs({ ...f, limit: PAGE, offset })}`, 10000);

  return (
    <>
      <PageHeader title="Calls" subtitle="Every call with its transcript, recording, outcome and the lead it produced." />
      <ErrorNote error={error} />
      <div className="mb-4 flex flex-wrap gap-3">
        <Select label="Status" value={f.status} onChange={set("status")}
          options={{ in_progress: "Live", completed: "Completed", failed: "Failed", dropped: "Dropped", queued: "Queued", ringing: "Ringing" }} />
        <Select label="Outcome" value={f.outcome} onChange={set("outcome")} options={OUTCOME_LABEL} />
        <Select label="Failure" value={f.failure_reason} onChange={set("failure_reason")} options={FAILURE_LABEL} />
        <Select label="Language" value={f.language} onChange={set("language")} options={LANG_LABEL} />
        <Select label="Direction" value={f.direction} onChange={set("direction")} options={{ inbound: "Inbound", outbound: "Outbound" }} />
      </div>
      <Card pad={false}>
        {data?.items.length ? <CallsTable calls={data.items} /> : <Empty>{loading ? "Loading…" : "No calls match these filters."}</Empty>}
      </Card>
      {data && data.total > PAGE && (
        <div className="mt-3 flex items-center justify-between text-sm text-muted">
          <span className="tabular">{offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}</span>
          <div className="flex gap-2">
            <button className="btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>← Newer</button>
            <button className="btn" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Older →</button>
          </div>
        </div>
      )}
    </>
  );
}
