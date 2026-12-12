"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { CallsTable } from "@/components/CallsTable";
import { Badge, Card, Empty, ErrorNote, Field, PageHeader, TierBadge } from "@/components/ui";
import type { Call, CustomerDetail, Page } from "@/lib/api";
import { LANG_LABEL, formatBudget, formatDateTime } from "@/lib/format";
import { useApi } from "@/lib/useApi";

export default function CustomerDetailView() {
  const { id } = useParams<{ id: string }>();
  const { data: c, error } = useApi<CustomerDetail>(`/api/customers/${id}`);
  const calls = useApi<Page<Call>>(`/api/calls?customer_id=${id}&limit=100`);

  if (error && !c) return <ErrorNote error={error} />;
  if (!c) return <p className="text-sm text-muted">Loading customer…</p>;

  return (
    <>
      <div className="mb-2 text-sm"><Link href="/customers" className="text-accent hover:underline">← Customers</Link></div>
      <PageHeader title={c.name || "Unknown caller"} subtitle={c.phone ?? undefined} />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4">
          <Card title="Profile">
            <dl className="divide-y divide-line">
              <Field label="Phone">{c.phone}</Field>
              <Field label="Email">{c.email}</Field>
              <Field label="Preferred language">{c.preferred_language ? LANG_LABEL[c.preferred_language] : null}</Field>
              <Field label="First seen">{formatDateTime(c.created_at)}</Field>
            </dl>
          </Card>
          <Card title="What the agent remembers">
            {c.memories.length ? (
              <ul className="space-y-2 text-sm">
                {c.memories.map((m) => (
                  <li key={m.id} className="flex gap-2">
                    <Badge>{m.kind.replace(/_/g, " ")}</Badge>
                    <span>{m.content}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted">Nothing yet. Memories are saved after each call and used on the next one.</p>
            )}
          </Card>
        </div>
        <div className="space-y-4 lg:col-span-2">
          <Card title="Leads" pad={false}>
            {c.leads.length ? (
              <table className="data">
                <thead><tr><th>Tier</th><th>Requirement</th><th>Budget</th><th>Updated</th><th /></tr></thead>
                <tbody>
                  {c.leads.map((l) => (
                    <tr key={l.id}>
                      <td><TierBadge tier={l.tier} score={l.score} /></td>
                      <td>{[l.requirement, l.location].filter(Boolean).join(" · ") || "—"}</td>
                      <td>{formatBudget(l.budget_min, l.budget_max, l.budget_raw)}</td>
                      <td className="text-muted">{formatDateTime(l.updated_at)}</td>
                      <td className="text-right"><Link href={`/leads/${l.id}`} className="text-accent hover:underline">Open →</Link></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <Empty>No leads.</Empty>}
          </Card>
          <Card title="Calls" pad={false}>
            {calls.data?.items.length ? <CallsTable calls={calls.data.items} compact /> : <Empty>No calls.</Empty>}
          </Card>
        </div>
      </div>
    </>
  );
}
