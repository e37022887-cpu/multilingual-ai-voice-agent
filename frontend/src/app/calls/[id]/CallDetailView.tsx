"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { ChangeList, LeadFields, QualificationPanel, leadViewFromLead } from "@/components/lead";
import { Transcript } from "@/components/Transcript";
import { Badge, Card, ErrorNote, Field, LangChips, PageHeader, StatusBadge } from "@/components/ui";
import { API_URL, type CallDetail, type Health } from "@/lib/api";
import { formatDateTime, formatDuration, formatMs, label, shortId } from "@/lib/format";
import { useApi } from "@/lib/useApi";

const HIDDEN_EVENTS = new Set(["turn_latency"]);

function eventText(type: string, p: Record<string, unknown>): string {
  const parts = Object.entries(p)
    .filter(([, v]) => v !== null && v !== undefined && v !== "" && typeof v !== "object")
    .map(([k, v]) => `${k.replace(/_/g, " ")}: ${String(v).slice(0, 80)}`);
  return parts.join(" · ");
}

export default function CallDetailView() {
  const { id } = useParams<{ id: string }>();
  const [live, setLive] = useState(true);
  const { data: call, error } = useApi<CallDetail>(`/api/calls/${id}`, live ? 2000 : undefined);
  const health = useApi<Health>("/health");
  const [showAllEvents, setShowAllEvents] = useState(false);

  // Poll while the call is live or its summary is still being written.
  const finished = !!call && !["in_progress", "queued", "ringing"].includes(call.status) && !!call.summary;
  if (finished && live) setLive(false); // React's "adjust state during render" pattern
  if (error && !call) return <ErrorNote error={error} />;
  if (!call) return <p className="text-sm text-muted">Loading call…</p>;

  const latencies = call.events.filter((e) => e.type === "turn_latency").map((e) => Number(e.payload.ms));
  const events = call.events.filter((e) => showAllEvents || !HIDDEN_EVENTS.has(e.type));
  const name = call.customer?.name;

  return (
    <>
      <div className="mb-2 text-sm">
        <Link href="/calls" className="text-accent hover:underline">← Calls</Link>
      </div>
      <PageHeader
        title={name ? `Call with ${name}` : `Call ${shortId(call.id)}`}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <StatusBadge status={call.status} outcome={call.outcome} failure={call.failure_reason} />
            <span className="capitalize">{call.direction} · {call.channel}</span>
            <span>· {formatDateTime(call.started_at ?? call.created_at)}</span>
            {call.customer?.phone && <span>· {call.customer.phone}</span>}
          </span>
        }
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          {call.summary && (
            <Card title="Summary">
              <p className="text-[15px] leading-relaxed">{call.summary}</p>
              <div className="mt-3 flex flex-wrap gap-2 text-sm">
                {call.next_action && <Badge tone="accent">Next: {label({}, call.next_action)}</Badge>}
                {call.sentiment && <Badge>Sentiment: {call.sentiment}</Badge>}
              </div>
            </Card>
          )}

          {call.recording_path && (
            <Card title="Recording" actions={<span className="text-xs text-muted">Stereo: caller left, agent right</span>}>
              <audio controls preload="none" className="w-full" src={`${API_URL}/api/calls/${call.id}/recording`} />
            </Card>
          )}

          <Card title={`Transcript (${call.turns.length} turns)`} actions={call.status === "in_progress" && <Badge tone="accent">● Live</Badge>}>
            {call.turns.length ? (
              <Transcript
                agentName={health.data?.agent?.name}
                lines={call.turns.map((t) => ({
                  key: t.id,
                  speaker: t.speaker,
                  text: t.text,
                  language: t.language,
                  interrupted: t.interrupted,
                  confidence: t.stt_confidence,
                  latency_ms: t.latency_ms,
                  intent: t.speaker === "customer" ? t.intent : null,
                }))}
              />
            ) : (
              <p className="text-sm text-muted">No turns yet.</p>
            )}
          </Card>

          <Card
            title="Event log"
            actions={
              <label className="flex items-center gap-1.5 text-xs text-muted">
                <input type="checkbox" checked={showAllEvents} onChange={(e) => setShowAllEvents(e.target.checked)} /> Show latency events
              </label>
            }
            pad={false}
          >
            <div className="max-h-80 overflow-auto">
              <table className="data">
                <tbody>
                  {events.map((e) => (
                    <tr key={e.id}>
                      <td className="tabular w-20 whitespace-nowrap text-xs text-faint">{(e.ts_ms / 1000).toFixed(1)} s</td>
                      <td className="w-44 whitespace-nowrap font-medium">{e.type.replace(/_/g, " ")}</td>
                      <td className="text-xs text-muted">{eventText(e.type, e.payload)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </div>

        <div className="space-y-4">
          <Card title="Lead" actions={call.lead && <Link href={`/leads/${call.lead.id}`} className="text-xs text-accent hover:underline">Open lead →</Link>}>
            {call.lead ? (
              <>
                <LeadFields lead={leadViewFromLead(call.lead, name)} />
                <div className="mt-4 border-t border-line pt-4">
                  <QualificationPanel q={call.lead.qualification_details} />
                </div>
              </>
            ) : (
              <p className="text-sm text-muted">No lead for this call.</p>
            )}
          </Card>

          <Card title="What changed during the call">
            <ChangeList changes={call.field_changes} />
          </Card>

          <Card title="Call metrics">
            <dl className="divide-y divide-line">
              <Field label="Duration">{formatDuration(call.duration_s)}</Field>
              <Field label="Languages"><LangChips langs={call.languages_used} /></Field>
              <Field label="Language switches">{call.language_switches}</Field>
              <Field label="Interruptions">{call.interruptions}</Field>
              <Field label="Silence reprompts">{call.silence_reprompts}</Field>
              <Field label="Retries">{call.retries}</Field>
              <Field label="Avg LLM response">{formatMs(call.avg_response_latency_ms)}</Field>
              {latencies.length > 0 && (
                <Field label="Voice reply time (avg)">{formatMs(latencies.reduce((a, b) => a + b, 0) / latencies.length)}</Field>
              )}
            </dl>
            {call.customer && (
              <Link href={`/customers/${call.customer.id}`} className="mt-3 inline-block text-sm text-accent hover:underline">
                Customer history →
              </Link>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
