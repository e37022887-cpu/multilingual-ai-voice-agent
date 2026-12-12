import type { FieldChange, Lead, Qualification } from "@/lib/api";
import { FIELD_LABEL, formatBudget, formatDateTime, label } from "@/lib/format";
import { Badge, Field, ScoreBar, TierBadge } from "./ui";

export interface LeadView {
  name?: string | null;
  requirement?: string | null;
  location?: string | null;
  budget?: string | null;
  timeline?: string | null;
  interest_level?: string | null;
  preferred_callback_time?: string | null;
  unconfirmed_fields?: string[];
}

export function leadViewFromLead(lead: Lead, name?: string | null): LeadView {
  return {
    name,
    requirement: lead.requirement,
    location: lead.location,
    budget: lead.budget_min !== null || lead.budget_max !== null || lead.budget_raw ? formatBudget(lead.budget_min, lead.budget_max, lead.budget_raw) : null,
    timeline: lead.timeline_months ? `${lead.timeline_months} month${lead.timeline_months === 1 ? "" : "s"}` : null,
    interest_level: lead.interest_level,
    preferred_callback_time: lead.preferred_callback_time ? formatDateTime(lead.preferred_callback_time) : lead.callback_raw,
    unconfirmed_fields: lead.unconfirmed_fields,
  };
}

function isoish(v: string | null | undefined): string | null | undefined {
  // Live snapshots send ISO strings for the callback time.
  if (v && /^\d{4}-\d{2}-\d{2}T/.test(v)) return formatDateTime(v);
  return v;
}

export function LeadFields({ lead }: { lead: LeadView }) {
  const unconfirmed = new Set(lead.unconfirmed_fields ?? []);
  const val = (key: string, v: string | null | undefined) =>
    v ? (
      <span className="inline-flex items-center gap-1.5">
        {v}
        {unconfirmed.has(key) && <Badge tone="warn" title="The caller gave two different answers and never confirmed one">unconfirmed</Badge>}
      </span>
    ) : null;
  return (
    <dl className="divide-y divide-line">
      <Field label="Name">{val("name", lead.name)}</Field>
      <Field label="Requirement">{val("requirement", lead.requirement)}</Field>
      <Field label="Location">{val("location", lead.location)}</Field>
      <Field label="Budget">{val("budget", lead.budget)}</Field>
      <Field label="Timeline">{val("timeline", lead.timeline)}</Field>
      <Field label="Interest">{val("interest_level", lead.interest_level ? lead.interest_level[0].toUpperCase() + lead.interest_level.slice(1) : null)}</Field>
      <Field label="Callback">{val("preferred_callback_time", isoish(lead.preferred_callback_time))}</Field>
    </dl>
  );
}

export function QualificationPanel({ q }: { q: Partial<Qualification> | null | undefined }) {
  if (!q || q.score === undefined) return <p className="text-sm text-muted">Not scored yet.</p>;
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <TierBadge tier={q.tier} />
        <span className="text-xs capitalize text-muted">{q.status}</span>
      </div>
      <ScoreBar score={q.score} max={q.max_score ?? 100} />
      {q.disqualified_reason && (
        <p className="text-sm text-critical-ink">✕ Disqualified: {label({}, q.disqualified_reason)}</p>
      )}
      {!!q.matched_rules?.length && (
        <ul className="space-y-1 text-sm">
          {q.matched_rules.map((r, i) => (
            <li key={i} className="flex justify-between gap-2">
              <span className="text-muted">✓ {r.label ?? `${r.field} ${r.op}`}</span>
              <span className="tabular font-medium text-good-ink">+{r.points}</span>
            </li>
          ))}
        </ul>
      )}
      {(() => {
        // Interest is judged from the conversation, never asked, so it isn't "still to ask".
        const ask = (q.open_opportunities ?? []).filter((o) => o.field !== "interest_level");
        const judged = (q.open_opportunities ?? []).find((o) => o.field === "interest_level");
        return (
          <>
            {!!ask.length && (
              <div className="text-xs text-muted">
                Still to ask: {ask.map((o) => `${label(FIELD_LABEL, o.field)} (+${o.points})`).join(", ")}
              </div>
            )}
            {judged && (
              <div className="text-xs text-muted">Interest: not judged yet (+{judged.points} if high), read from how the caller responds</div>
            )}
          </>
        );
      })()}
      {!!q.missing_fields?.length && (
        <div className="text-xs text-muted">Required but missing: {q.missing_fields.map((f) => label(FIELD_LABEL, f)).join(", ")}</div>
      )}
    </div>
  );
}

const CHANGE_TONE: Record<string, "neutral" | "accent" | "bad" | "warn" | "good"> = {
  initial: "neutral",
  update: "accent",
  correction: "accent",
  contradiction: "bad",
  unconfirmed: "warn",
  manual: "neutral",
};

export function ChangeTypeBadge({ type, resolved }: { type: string; resolved?: boolean }) {
  const icon = type === "contradiction" ? "⚠" : type === "unconfirmed" ? "?" : type === "initial" ? "+" : "↻";
  return (
    <Badge tone={CHANGE_TONE[type] ?? "neutral"} title={type === "contradiction" ? (resolved ? "Clarified with the caller" : "Waiting for the caller to clarify") : undefined}>
      <span aria-hidden>{icon}</span>
      {type}
      {type === "contradiction" && (resolved ? " · resolved" : " · open")}
    </Badge>
  );
}

export function ChangeList({ changes }: { changes: (Pick<FieldChange, "field" | "old_value" | "new_value" | "change_type" | "resolved"> & { id?: string; turn_seq?: number | null })[] }) {
  if (!changes.length) return <p className="text-sm text-muted">No details captured yet.</p>;
  return (
    <ol className="space-y-2 text-sm">
      {changes.map((c, i) => (
        <li key={c.id ?? i} className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <ChangeTypeBadge type={c.change_type} resolved={c.resolved} />
          <span className="font-medium">{label(FIELD_LABEL, c.field)}</span>
          {c.old_value && (
            <>
              <span className="text-muted line-through decoration-1">{c.old_value}</span>
              <span aria-hidden className="text-faint">→</span>
            </>
          )}
          <span>{c.new_value ?? <span className="text-faint">—</span>}</span>
          {c.turn_seq !== undefined && c.turn_seq !== null && <span className="text-xs text-faint">turn {c.turn_seq}</span>}
        </li>
      ))}
    </ol>
  );
}
