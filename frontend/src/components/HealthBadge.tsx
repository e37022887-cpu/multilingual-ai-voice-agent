"use client";

import type { Health } from "@/lib/api";
import { useApi } from "@/lib/useApi";

export function HealthBadge() {
  const { data, error } = useApi<Health>("/health", 15000);
  if (error) {
    return (
      <div className="rounded-lg border border-line px-3 py-2 text-xs">
        <span className="text-critical-ink">● Backend offline</span>
      </div>
    );
  }
  if (!data) return <div className="h-[58px] rounded-lg border border-line" />;
  return (
    <div className="rounded-lg border border-line px-3 py-2 text-xs leading-5 text-muted">
      <div>
        <span className="text-good-ink">●</span> Backend online
      </div>
      <div>
        Brain:{" "}
        <span className="text-ink">
          {data.brain === "mock"
            ? "offline (rule-based)"
            : data.llm_model
              ? `${data.brain} (${data.llm_model})`
              : data.brain}
        </span>
      </div>
      <div>
        STT <span className="text-ink">{data.stt}</span> · TTS <span className="text-ink">{data.tts}</span>
      </div>
    </div>
  );
}
