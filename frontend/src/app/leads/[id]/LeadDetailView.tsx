"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { type FormEvent, useState } from "react";
import { CallsTable } from "@/components/CallsTable";
import { ChangeList, LeadFields, QualificationPanel, leadViewFromLead } from "@/components/lead";
import { Card, Empty, ErrorNote, PageHeader } from "@/components/ui";
import { type Call, type Lead, type Page, api } from "@/lib/api";
import { useApi } from "@/lib/useApi";

/** "50 lakh" / "1.2 crore" / "4500000" -> rupees */
function parseINR(s: string): number | null {
  const m = s.trim().toLowerCase().match(/^([\d.,]+)\s*(lakh|lac|l|crore|cr)?$/);
  if (!m) return null;
  const n = parseFloat(m[1].replace(/,/g, ""));
  if (Number.isNaN(n)) return null;
  const unit = m[2];
  return Math.round(unit?.startsWith("c") ? n * 1e7 : unit ? n * 1e5 : n);
}

function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (x: number) => String(x).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function EditForm({ lead, onSaved }: { lead: Lead; onSaved: (l: Lead) => void }) {
  const [form, setForm] = useState({
    requirement: lead.requirement ?? "",
    location: lead.location ?? "",
    budget_max: lead.budget_max ? String(lead.budget_max) : "",
    interest_level: lead.interest_level ?? "",
    timeline_months: lead.timeline_months ? String(lead.timeline_months) : "",
    preferred_callback_time: toLocalInput(lead.preferred_callback_time),
  });
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  async function submit(e: FormEvent) {
    e.preventDefault();
    const patch: Record<string, unknown> = {};
    if (form.requirement !== (lead.requirement ?? "")) patch.requirement = form.requirement;
    if (form.location !== (lead.location ?? "")) patch.location = form.location;
    if (form.budget_max && form.budget_max !== String(lead.budget_max ?? "")) {
      const v = parseINR(form.budget_max);
      if (v === null) return setMsg("Budget: use a number, or e.g. “50 lakh” / “1.2 crore”.");
      patch.budget_max = v;
    }
    if (form.interest_level && form.interest_level !== lead.interest_level) patch.interest_level = form.interest_level;
    if (form.timeline_months && form.timeline_months !== String(lead.timeline_months ?? "")) patch.timeline_months = Number(form.timeline_months);
    if (form.preferred_callback_time && form.preferred_callback_time !== toLocalInput(lead.preferred_callback_time)) {
      patch.preferred_callback_time = new Date(form.preferred_callback_time).toISOString();
    }
    if (!Object.keys(patch).length) return setMsg("Nothing changed.");
    setBusy(true);
    try {
      const updated = await api<Lead>(`/api/leads/${lead.id}`, { method: "PATCH", json: patch });
      onSaved(updated);
      setMsg("Saved and re-scored.");
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const row = "flex flex-col gap-1 text-xs text-muted";
  return (
    <form onSubmit={submit} className="space-y-3">
      <label className={row}>Requirement<input className="input" value={form.requirement} onChange={set("requirement")} placeholder="2BHK" /></label>
      <label className={row}>Location<input className="input" value={form.location} onChange={set("location")} placeholder="Pune" /></label>
      <label className={row}>Budget (max)<input className="input" value={form.budget_max} onChange={set("budget_max")} placeholder="60 lakh" /></label>
      <label className={row}>Interest
        <select className="input" value={form.interest_level} onChange={set("interest_level")}>
          <option value="">—</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option>
        </select>
      </label>
      <label className={row}>Timeline (months)<input className="input" type="number" min={0} value={form.timeline_months} onChange={set("timeline_months")} /></label>
      <label className={row}>Callback time<input className="input" type="datetime-local" value={form.preferred_callback_time} onChange={set("preferred_callback_time")} /></label>
      <div className="flex items-center gap-3">
        <button className="btn btn-primary" disabled={busy}>Save</button>
        {msg && <span className="text-sm text-muted" role="status">{msg}</span>}
      </div>
    </form>
  );
}

export default function LeadDetailView() {
  const { id } = useParams<{ id: string }>();
  const { data: lead, error, setData } = useApi<Lead>(`/api/leads/${id}`);
  const calls = useApi<Page<Call>>(lead ? `/api/calls?customer_id=${lead.customer_id}&limit=50` : null);
  const [editing, setEditing] = useState(false);
  const [rescoring, setRescoring] = useState(false);

  if (error && !lead) return <ErrorNote error={error} />;
  if (!lead) return <p className="text-sm text-muted">Loading lead…</p>;

  async function rescore() {
    setRescoring(true);
    try {
      setData(await api<Lead>(`/api/leads/${id}/rescore`, { method: "POST" }));
      calls.reload();
    } finally {
      setRescoring(false);
    }
  }

  return (
    <>
      <div className="mb-2 text-sm"><Link href="/leads" className="text-accent hover:underline">← Leads</Link></div>
      <PageHeader
        title={lead.customer?.name ? `${lead.customer.name}’s lead` : "Lead"}
        subtitle={lead.customer && <Link href={`/customers/${lead.customer.id}`} className="text-accent hover:underline">{lead.customer.phone ?? "Customer"} →</Link>}
        actions={
          <>
            <button className="btn" onClick={rescore} disabled={rescoring} title="Score again with the active rule set">
              {rescoring ? "Scoring…" : "Re-score with active rules"}
            </button>
            <button className="btn" onClick={() => setEditing(!editing)}>{editing ? "Close editor" : "Edit"}</button>
          </>
        }
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4">
          <Card title="Details">
            {editing ? (
              <EditForm lead={lead} onSaved={(l) => { setData(l); setEditing(false); calls.reload(); }} />
            ) : (
              <LeadFields lead={leadViewFromLead(lead, lead.customer?.name)} />
            )}
          </Card>
          <Card title="Qualification"><QualificationPanel q={lead.qualification_details} /></Card>
        </div>
        <div className="space-y-4 lg:col-span-2">
          <Card title="Change history">
            <ChangeList changes={lead.field_changes ?? []} />
          </Card>
          <Card title="Calls" pad={false}>
            {calls.data?.items.length ? <CallsTable calls={calls.data.items} compact /> : <Empty>No calls.</Empty>}
          </Card>
        </div>
      </div>
    </>
  );
}
