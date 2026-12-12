import { Suspense } from "react";
import LeadDetailView from "./LeadDetailView";

export default function LeadDetailPage() {
  return (
    <Suspense fallback={<p className="text-sm text-muted">Loading lead…</p>}>
      <LeadDetailView />
    </Suspense>
  );
}
