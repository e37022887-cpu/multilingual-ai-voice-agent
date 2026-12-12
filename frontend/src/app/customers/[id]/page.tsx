import { Suspense } from "react";
import CustomerDetailView from "./CustomerDetailView";

export default function CustomerDetailPage() {
  return (
    <Suspense fallback={<p className="text-sm text-muted">Loading customer…</p>}>
      <CustomerDetailView />
    </Suspense>
  );
}
