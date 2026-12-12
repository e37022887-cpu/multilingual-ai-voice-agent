"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Card, Empty, ErrorNote, PageHeader } from "@/components/ui";
import { type Customer, type Page, qs } from "@/lib/api";
import { LANG_LABEL, formatDateTime } from "@/lib/format";
import { useApi } from "@/lib/useApi";

export default function CustomersPage() {
  const router = useRouter();
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setDebounced(q), 250);
    return () => clearTimeout(t);
  }, [q]);
  const { data, error, loading } = useApi<Page<Customer>>(`/api/customers${qs({ q: debounced, limit: 200 })}`);

  return (
    <>
      <PageHeader title="Customers" subtitle="People the agent has spoken to, and what it remembers about them." />
      <ErrorNote error={error} />
      <input className="input mb-4 w-full max-w-sm" type="search" placeholder="Search name or phone" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search customers" />
      <Card pad={false}>
        {data?.items.length ? (
          <table className="data">
            <thead>
              <tr><th>Name</th><th>Phone</th><th>Language</th><th>Last seen</th></tr>
            </thead>
            <tbody>
              {data.items.map((c) => (
                <tr key={c.id} className="clickable" tabIndex={0} onClick={() => router.push(`/customers/${c.id}`)}
                  onKeyDown={(e) => e.key === "Enter" && router.push(`/customers/${c.id}`)}>
                  <td className="font-medium">{c.name || <span className="text-muted">Unknown</span>}</td>
                  <td className="tabular">{c.phone || "—"}</td>
                  <td>{c.preferred_language ? LANG_LABEL[c.preferred_language] ?? c.preferred_language : "—"}</td>
                  <td className="text-muted">{formatDateTime(c.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Empty>{loading ? "Loading…" : "No customers found."}</Empty>
        )}
      </Card>
    </>
  );
}
