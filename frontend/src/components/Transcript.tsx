import type { ReactNode } from "react";
import { LANG_LABEL, formatMs } from "@/lib/format";

export interface TranscriptLine {
  key: string | number;
  speaker: "agent" | "customer" | string;
  text: string;
  language?: string | null;
  interrupted?: boolean;
  confidence?: number | null;
  latency_ms?: number | null;
  intent?: string | null;
  pending?: boolean; // interim recognition
  extra?: ReactNode;
}

export function Transcript({ lines, agentName = "Agent" }: { lines: TranscriptLine[]; agentName?: string }) {
  return (
    <ol className="space-y-3">
      {lines.map((l) => {
        const agent = l.speaker === "agent";
        return (
          <li key={l.key} className={`flex ${agent ? "justify-start" : "justify-end"}`}>
            <div className={`max-w-[85%] ${agent ? "" : "text-right"}`}>
              <div className="mb-0.5 flex items-center gap-1.5 text-xs text-muted" style={{ justifyContent: agent ? "flex-start" : "flex-end" }}>
                <span className="font-medium">{agent ? agentName : "Caller"}</span>
                {l.language && <span>· {LANG_LABEL[l.language] ?? l.language}</span>}
                {l.intent && <span>· {l.intent.replace(/_/g, " ")}</span>}
                {l.confidence !== undefined && l.confidence !== null && l.confidence < 1 && (
                  <span title="Speech recognition confidence">· {Math.round(l.confidence * 100)}%</span>
                )}
                {l.latency_ms !== undefined && l.latency_ms !== null && <span title="Time to reply">· {formatMs(l.latency_ms)}</span>}
              </div>
              <div
                className={`inline-block whitespace-pre-wrap rounded-2xl px-3.5 py-2 text-left text-[15px] leading-relaxed ${
                  agent ? "rounded-tl-sm bg-agent" : "rounded-tr-sm bg-caller"
                } ${l.pending ? "italic text-muted" : ""}`}
              >
                {l.text}
                {l.interrupted && (
                  <span className="ml-1.5 whitespace-nowrap text-xs font-medium not-italic text-critical-ink" title="The caller interrupted; only this part was heard">
                    ✂ interrupted
                  </span>
                )}
              </div>
              {l.extra}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
