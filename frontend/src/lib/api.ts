// Typed client for the FastAPI backend. All calls run in the browser.

/** Backend address. Empty = same origin as the page (production behind scripts/serve.mjs). */
export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

/** WebSocket address for a backend path, e.g. wsUrl("/ws/live"). */
export function wsUrl(path: string): string {
  if (API_URL) return API_URL.replace(/^http/, "ws") + path;
  const { protocol, host } = window.location;
  return `${protocol === "https:" ? "wss" : "ws"}://${host}${path}`;
}

export interface Me {
  admin: boolean;
  login_required: boolean;
}

export type Lang = "en" | "hi" | "hinglish";

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Customer {
  id: string;
  phone: string | null;
  name: string | null;
  email: string | null;
  preferred_language: string | null;
  created_at: string;
  updated_at: string;
}

export interface Memory {
  id: string;
  kind: string;
  content: string;
  source_call_id: string | null;
  created_at: string;
}

export interface FieldChange {
  id: string;
  call_id: string | null;
  turn_seq: number | null;
  field: string;
  old_value: string | null;
  new_value: string | null;
  change_type: string;
  resolved: boolean;
  created_at: string;
}

export interface MatchedRule {
  field: string;
  op: string;
  value?: unknown;
  points: number;
  label?: string;
}

export interface Qualification {
  score: number;
  max_score: number;
  tier: string;
  status: string;
  matched_rules: MatchedRule[];
  missing_fields: string[];
  disqualified_reason: string | null;
  open_opportunities: { field: string; points: number; label?: string }[];
}

export interface Lead {
  id: string;
  customer_id: string;
  requirement: string | null;
  location: string | null;
  budget_min: number | null;
  budget_max: number | null;
  budget_currency: string;
  budget_raw: string | null;
  interest_level: string | null;
  preferred_callback_time: string | null;
  callback_raw: string | null;
  timeline_months: number | null;
  score: number;
  tier: string | null;
  qualification_status: string;
  qualification_details: Partial<Qualification>;
  unconfirmed_fields: string[];
  rule_set_id: string | null;
  created_at: string;
  updated_at: string;
  customer?: Customer | null;
  field_changes?: FieldChange[];
}

export interface CustomerDetail extends Customer {
  memories: Memory[];
  leads: Lead[];
}

export interface Turn {
  id: string;
  seq: number;
  speaker: "agent" | "customer" | string;
  text: string;
  text_romanized: string | null;
  language: string | null;
  stt_confidence: number | null;
  start_ms: number | null;
  end_ms: number | null;
  interrupted: boolean;
  intent: string | null;
  latency_ms: number | null;
  created_at: string;
}

export interface CallEvent {
  id: string;
  ts_ms: number;
  type: string;
  payload: Record<string, unknown>;
}

export interface Call {
  id: string;
  customer_id: string | null;
  lead_id: string | null;
  direction: string;
  channel: string;
  status: string;
  outcome: string | null;
  failure_reason: string | null;
  created_at: string;
  started_at: string | null;
  answered_at: string | null;
  ended_at: string | null;
  duration_s: number | null;
  languages_used: string[];
  language_switches: number;
  interruptions: number;
  silence_reprompts: number;
  retries: number;
  avg_response_latency_ms: number | null;
  recording_path: string | null;
  summary: string | null;
  next_action: string | null;
  sentiment: string | null;
  customer_name?: string | null;
  customer_phone?: string | null;
  lead_tier?: string | null;
  lead_score?: number | null;
}

export interface CallDetail extends Call {
  customer: Customer | null;
  lead: Lead | null;
  turns: Turn[];
  events: CallEvent[];
  field_changes: FieldChange[];
}

export interface CallCreated {
  call_id: string;
  customer_id: string | null;
  lead_id: string | null;
  status: string;
  greeting: string | null;
  ws_url: string;
}

export interface Overview {
  window_days: number;
  total_calls: number;
  in_progress: number;
  completed: number;
  failed: number;
  qualification_rate: number;
  avg_duration_s: number;
  avg_response_latency_ms: number | null;
  outcomes: Record<string, number>;
  failure_reasons: Record<string, number>;
  languages: Record<string, number>;
  calls_with_language_switch: number;
  total_interruptions: number;
  lead_tiers: Record<string, number>;
  direction: Record<string, number>;
}

export type TimeseriesRow = { date: string; total?: number } & Record<string, number | string>;

export interface RuleSet {
  id: string;
  name: string;
  version: number;
  is_active: boolean;
  rules: Record<string, unknown>;
  created_at: string;
}

export interface Health {
  status: string;
  brain: string;
  llm_model: string | null;
  database: string;
  stt: string;
  tts: string;
  agent?: { name: string; gender: "female" | "male"; company: string };
  twilio: boolean;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, init?: RequestInit & { json?: unknown }): Promise<T> {
  const { json, ...rest } = init ?? {};
  const res = await fetch(`${API_URL}${path}`, {
    ...rest,
    headers: { ...(json !== undefined ? { "Content-Type": "application/json" } : {}), ...rest.headers },
    body: json !== undefined ? JSON.stringify(json) : rest.body,
    cache: "no-store",
    credentials: "include",
  });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      const d = body.detail;
      msg = typeof d === "string" ? d : Array.isArray(d?.errors) ? d.errors.join("; ") : JSON.stringify(d ?? body);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export function qs(params: Record<string, string | number | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}
