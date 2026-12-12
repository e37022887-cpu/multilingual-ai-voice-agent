// Display helpers. None of these read the current time during render of an empty page,
// which keeps them safe for Next's prerendering.

export const LANG_LABEL: Record<string, string> = { en: "English", hi: "Hindi", hinglish: "Hinglish" };

export const OUTCOME_LABEL: Record<string, string> = {
  qualified: "Qualified",
  callback_scheduled: "Callback scheduled",
  nurture: "Nurture",
  unqualified: "Not qualified",
  not_interested: "Not interested",
  escalated: "Escalated",
};

export const FAILURE_LABEL: Record<string, string> = {
  SILENCE_TIMEOUT: "Silence timeout",
  UNCLEAR_AUDIO: "Unclear audio",
  LLM_ERROR: "LLM error",
  STT_ERROR: "STT error",
  DROPPED: "Caller dropped",
  NO_ANSWER: "No answer",
  UNQUALIFIED: "Disqualified lead",
};

export const FIELD_LABEL: Record<string, string> = {
  name: "Name",
  requirement: "Requirement",
  location: "Location",
  budget: "Budget",
  interest_level: "Interest",
  preferred_callback_time: "Callback time",
  timeline: "Timeline",
  timeline_months: "Timeline",
};

export function label(map: Record<string, string>, key: string | null | undefined): string {
  if (!key) return "—";
  return map[key] ?? key.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

export function formatINR(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  if (n >= 1e7) return `₹${trim(n / 1e7)} crore`;
  if (n >= 1e5) return `₹${trim(n / 1e5)} lakh`;
  return `₹${n.toLocaleString("en-IN")}`;
}

function trim(x: number): string {
  return x.toFixed(2).replace(/\.?0+$/, "");
}

export function formatBudget(min: number | null, max: number | null, raw?: string | null): string {
  if (min === null && max === null) return raw || "—";
  if (min !== null && max !== null && min !== max) return `${formatINR(min)} – ${formatINR(max)}`;
  return formatINR(max ?? min);
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-IN", {
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function formatDuration(s: number | null | undefined): string {
  if (s === null || s === undefined) return "—";
  const m = Math.floor(s / 60);
  const sec = Math.round(s % 60);
  return m ? `${m}m ${sec.toString().padStart(2, "0")}s` : `${sec}s`;
}

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
}

export function pct(x: number): string {
  return `${Math.round(x * 100)}%`;
}

export function shortId(id: string): string {
  return id.slice(0, 8);
}
