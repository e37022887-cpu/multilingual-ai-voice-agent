import type { ReactNode } from "react";
import { FAILURE_LABEL, LANG_LABEL, OUTCOME_LABEL, label } from "@/lib/format";

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Card({ title, actions, children, className = "", pad = true }: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  pad?: boolean;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
          <h2 className="text-sm font-semibold">{title}</h2>
          {actions}
        </header>
      )}
      <div className={pad ? "p-4" : ""}>{children}</div>
    </section>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="card px-4 py-3">
      <div className="text-xs font-medium text-muted">{label}</div>
      <div className="mt-1 text-2xl font-semibold tracking-tight">{value}</div>
      {hint && <div className="mt-0.5 text-xs text-muted">{hint}</div>}
    </div>
  );
}

type Tone = "neutral" | "accent" | "good" | "warn" | "bad" | "hot";

const TONES: Record<Tone, string> = {
  neutral: "bg-surface-2 text-muted border-line",
  accent: "bg-accent-soft text-accent border-transparent",
  good: "bg-[color-mix(in_srgb,var(--good)_14%,transparent)] text-good-ink border-transparent",
  warn: "bg-[color-mix(in_srgb,var(--warning)_22%,transparent)] text-ink border-transparent",
  bad: "bg-[color-mix(in_srgb,var(--critical)_14%,transparent)] text-critical-ink border-transparent",
  hot: "bg-[color-mix(in_srgb,var(--serious)_24%,transparent)] text-ink border-transparent",
};

export function Badge({ tone = "neutral", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium ${TONES[tone]}`}>
      {children}
    </span>
  );
}

export function TierBadge({ tier, score }: { tier: string | null | undefined; score?: number | null }) {
  if (!tier) return <span className="text-faint">—</span>;
  const tone: Tone = tier === "HOT" ? "hot" : tier === "WARM" ? "warn" : tier === "DISQUALIFIED" ? "bad" : "neutral";
  const icon = tier === "HOT" ? "▲" : tier === "WARM" ? "●" : tier === "DISQUALIFIED" ? "✕" : "▽";
  return (
    <Badge tone={tone}>
      <span aria-hidden>{icon}</span>
      {tier}
      {score !== undefined && score !== null && <span className="tabular opacity-75">· {score}</span>}
    </Badge>
  );
}

export function StatusBadge({ status, outcome, failure }: { status: string; outcome?: string | null; failure?: string | null }) {
  if (status === "in_progress") return <Badge tone="accent"><span aria-hidden>●</span> Live</Badge>;
  if (status === "queued" || status === "ringing") return <Badge>{label({}, status)}</Badge>;
  // Completed calls can carry a reason too (UNQUALIFIED); only real failures get the red badge.
  if (failure && (status === "failed" || status === "dropped")) return <Badge tone="bad"><span aria-hidden>✕</span> {label(FAILURE_LABEL, failure)}</Badge>;
  if (outcome === "qualified") return <Badge tone="good"><span aria-hidden>✓</span> Qualified</Badge>;
  if (outcome) return <Badge>{label(OUTCOME_LABEL, outcome)}</Badge>;
  return <Badge>{label({}, status)}</Badge>;
}

export function LangChips({ langs }: { langs: string[] | null | undefined }) {
  if (!langs?.length) return <span className="text-faint">—</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {langs.map((l) => (
        <Badge key={l}>{LANG_LABEL[l] ?? l}</Badge>
      ))}
    </span>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="px-4 py-10 text-center text-sm text-muted">{children}</div>;
}

export function ErrorNote({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <div role="alert" className="mb-4 rounded-lg border border-[color-mix(in_srgb,var(--critical)_40%,transparent)] bg-[color-mix(in_srgb,var(--critical)_8%,transparent)] px-4 py-3 text-sm">
      <strong className="text-critical-ink">Can’t reach the backend.</strong> {error}
      <div className="mt-1 text-muted">
        Is it running? <code className="text-xs">cd backend; .venv\Scripts\python -m uvicorn app.main:app --reload</code>
      </div>
    </div>
  );
}

export function Field({ label: l, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4 py-1.5 text-sm">
      <dt className="text-muted">{l}</dt>
      <dd className="text-right font-medium">{children ?? <span className="text-faint">—</span>}</dd>
    </div>
  );
}

export function ScoreBar({ score, max }: { score: number; max: number }) {
  const w = max ? Math.min(100, (score / max) * 100) : 0;
  return (
    <div className="flex items-center gap-2">
      <div className="h-2 flex-1 overflow-hidden rounded-full bg-surface-2" role="meter" aria-valuenow={score} aria-valuemin={0} aria-valuemax={max} aria-label="Lead score">
        <div className="h-full rounded-full bg-accent transition-[width] duration-500" style={{ width: `${w}%` }} />
      </div>
      <span className="tabular text-sm font-semibold">{score}<span className="font-normal text-muted">/{max}</span></span>
    </div>
  );
}
