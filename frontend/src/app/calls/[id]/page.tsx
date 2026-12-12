import { Suspense } from "react";
import CallDetailView from "./CallDetailView";

export default function CallDetailPage() {
  return (
    <Suspense fallback={<p className="text-sm text-muted">Loading call…</p>}>
      <CallDetailView />
    </Suspense>
  );
}
