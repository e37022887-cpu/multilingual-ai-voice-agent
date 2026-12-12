"use client";

import { useState } from "react";
import { QualificationPanel } from "@/components/lead";
import { Badge, Card, ErrorNote, PageHeader } from "@/components/ui";
import { type Qualification, type RuleSet, api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { useApi } from "@/lib/useApi";

const SAMPLE = {
  name: "Rahul",
  requirement: "2BHK",
  location: "Pune",
  budget: { min: null, max: 6000000 },
  interest_level: "high",
  timeline_months: 3,
  preferred_callback_time: "2026-12-20T17:00:00+05:30",
  intent: "provide_info",
};

interface ValidateResult {
  valid: boolean;
  errors: string[];
  result: Qualification | null;
}

export default function RulesPage() {
  const sets = useApi<RuleSet[]>("/api/rules");
  const active = sets.data?.find((s) => s.is_active);
  // null = show the active rule set until the user edits or loads another version
  const [draft, setDraft] = useState<string | null>(null);
  const text = draft ?? (active ? JSON.stringify(active.rules, null, 2) : "");
  const setText = setDraft;
  const [sample, setSample] = useState(JSON.stringify(SAMPLE, null, 2));
  const [check, setCheck] = useState<ValidateResult | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function parse(): { rules: Record<string, unknown>; sample: Record<string, unknown> } | null {
    try {
      return { rules: JSON.parse(text), sample: JSON.parse(sample) };
    } catch (e) {
      setCheck({ valid: false, errors: [`Not valid JSON: ${e instanceof Error ? e.message : e}`], result: null });
      return null;
    }
  }

  async function validate() {
    const p = parse();
    if (!p) return;
    setCheck(await api<ValidateResult>("/api/rules/validate", { method: "POST", json: { rules: p.rules, sample_lead: p.sample } }));
  }

  async function save(activate: boolean) {
    const p = parse();
    if (!p) return;
    setBusy(true);
    setMsg(null);
    try {
      const rs = await api<RuleSet>("/api/rules", { method: "POST", json: { rules: p.rules, activate } });
      setMsg(`Saved as version ${rs.version}${activate ? " and activated. New calls use it now." : "."}`);
      sets.reload();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function activate(id: string) {
    await api(`/api/rules/${id}/activate`, { method: "POST" });
    sets.reload();
  }

  return (
    <>
      <PageHeader
        title="Qualification rules"
        subtitle="How leads are scored. Edit the JSON, test it on a sample lead, then save a new version. Old versions are kept."
      />
      <ErrorNote error={sets.error} />
      <div className="grid gap-4 xl:grid-cols-3">
        <Card
          title={active ? `Editing (based on ${active.name} v${active.version})` : "Rules"}
          className="xl:col-span-2"
          actions={
            <div className="flex gap-2">
              <button className="btn" onClick={validate}>Test</button>
              <button className="btn" onClick={() => save(false)} disabled={busy}>Save draft</button>
              <button className="btn btn-primary" onClick={() => save(true)} disabled={busy}>Save &amp; activate</button>
            </div>
          }
        >
          <textarea
            className="input h-[560px] w-full font-mono text-[13px] leading-5"
            spellCheck={false}
            value={text}
            onChange={(e) => { setText(e.target.value); setCheck(null); }}
            aria-label="Rule set JSON"
          />
          {msg && <p role="status" className="mt-2 text-sm text-muted">{msg}</p>}
          <details className="mt-3 text-sm text-muted">
            <summary className="cursor-pointer">Rule format</summary>
            <ul className="mt-2 list-disc space-y-1 pl-5">
              <li><code>scoring</code>: <code>{`{field, op, value, points, label}`}</code>. Ops: eq, neq, gt, gte, lt, lte, in, contains, exists, missing.</li>
              <li>Fields: name, requirement, location, budget.min, budget.max (rupees), interest_level, timeline_months, preferred_callback_time, intent.</li>
              <li>Threshold rules on one field add up (≥25L then ≥50L bonus); <code>eq</code> rules on one field are alternatives.</li>
              <li><code>disqualifiers</code> end scoring with a reason; <code>tiers</code> map a minimum score to a label and status.</li>
            </ul>
          </details>
        </Card>

        <div className="space-y-4">
          <Card title="Test on a sample lead">
            <textarea className="input h-56 w-full font-mono text-[13px] leading-5" spellCheck={false} value={sample}
              onChange={(e) => setSample(e.target.value)} aria-label="Sample lead JSON" />
            <button className="btn mt-2" onClick={validate}>Run test</button>
            {check && (
              <div className="mt-3 border-t border-line pt-3">
                {check.valid ? (
                  check.result ? <QualificationPanel q={check.result} /> : <p className="text-sm text-good-ink">✓ Rules are valid.</p>
                ) : (
                  <ul className="space-y-1 text-sm text-critical-ink">
                    {check.errors.map((e, i) => <li key={i}>✕ {e}</li>)}
                  </ul>
                )}
              </div>
            )}
          </Card>
          <Card title="Versions" pad={false}>
            <ul className="divide-y divide-line">
              {(sets.data ?? []).map((s) => (
                <li key={s.id} className="flex items-center justify-between gap-2 px-4 py-2.5 text-sm">
                  <div>
                    <div className="font-medium">{s.name} v{s.version}</div>
                    <div className="text-xs text-muted">{formatDateTime(s.created_at)}</div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button className="text-xs text-accent hover:underline" onClick={() => { setText(JSON.stringify(s.rules, null, 2)); setCheck(null); }}>
                      Load
                    </button>
                    {s.is_active ? <Badge tone="good">✓ Active</Badge> : <button className="btn py-1 text-xs" onClick={() => activate(s.id)}>Activate</button>}
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </>
  );
}
