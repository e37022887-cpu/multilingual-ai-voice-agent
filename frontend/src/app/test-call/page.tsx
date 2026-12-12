"use client";

import Link from "next/link";
import { type FormEvent, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ChangeList, LeadFields, type LeadView, QualificationPanel } from "@/components/lead";
import { Badge, Card, PageHeader } from "@/components/ui";
import { type CallCreated, type Health, type Qualification, api, wsUrl } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { FAILURE_LABEL, FIELD_LABEL, LANG_LABEL, OUTCOME_LABEL, label } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import { type BargeMode, type LocalEvt, type ServerMsg, VoiceClient, speechRecognitionSupported } from "@/lib/voiceClient";

type Phase = "setup" | "connecting" | "live" | "ended";

interface Seg { mark: number; text: string; played: boolean; cut: boolean }
interface Line {
  id: number;
  speaker: "agent" | "customer";
  segs: Seg[]; // agent lines are built from sentences
  text: string; // caller lines
  pending?: boolean;
  interrupted?: boolean;
  language?: string | null;
  closed?: boolean;
}
interface Change { field: string; old_value: string | null; new_value: string | null; change_type: string; resolved: boolean }
interface Pending { field: string; previous: string | null; new: string | null; times_asked: number }

const DEFAULT_PHONE = "+919876543210";
const noopSubscribe = () => () => {};

export default function TestCallPage() {
  const health = useApi<Health>("/health");
  const me = useMe();
  const visitor = me.data?.login_required === true && !me.data.admin;
  const [phase, setPhase] = useState<Phase>("setup");
  const [error, setError] = useState<string | null>(null);
  const [callId, setCallId] = useState<string | null>(null);

  // settings
  const [phone, setPhone] = useState(DEFAULT_PHONE);
  const [direction, setDirection] = useState<"inbound" | "outbound">("inbound");
  const [recLang, setRecLang] = useState("en-IN");
  // null = the default for this backend (server providers when their keys are set)
  const [sttChoice, setStt] = useState<"browser" | "server" | null>(null);
  const [ttsChoice, setTts] = useState<"server" | "browser" | null>(null);
  const [barge, setBarge] = useState<BargeMode>("words");
  const [useMic, setUseMic] = useState(true);
  const srSupported = useSyncExternalStore(noopSubscribe, speechRecognitionSupported, () => true);

  // live state
  const [lines, setLines] = useState<Line[]>([]);
  const [agentState, setAgentState] = useState("listening");
  const [level, setLevel] = useState(0);
  const [userSpeaking, setUserSpeaking] = useState(false);
  const [recog, setRecog] = useState<string | null>(null);
  const [lead, setLead] = useState<LeadView>({});
  const [qual, setQual] = useState<Partial<Qualification> | null>(null);
  const [changes, setChanges] = useState<Change[]>([]);
  const [pending, setPending] = useState<Pending[]>([]);
  const [language, setLanguage] = useState<string | null>(null);
  const [switches, setSwitches] = useState(0);
  const [intent, setIntent] = useState<string | null>(null);
  const [ended, setEnded] = useState<{ outcome?: string | null; failure_reason?: string | null; status?: string | null } | null>(null);
  const [typed, setTyped] = useState("");
  const [muted, setMuted] = useState(false);
  const [interrupts, setInterrupts] = useState(0);

  const client = useRef<VoiceClient | null>(null);
  const lineId = useRef(0);
  const scroller = useRef<HTMLDivElement>(null);
  const langRef = useRef<string | null>(null);

  const stt = sttChoice ?? (health.data?.stt === "deepgram" ? "server" : "browser");
  const tts = ttsChoice ?? (health.data && health.data.tts !== "browser" ? "server" : "browser");

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [lines]);

  useEffect(() => () => client.current?.shutdown(), []);

  // --- events from the server ------------------------------------------------------------------

  function onServer(m: ServerMsg) {
    switch (m.type) {
      case "state":
        setAgentState(String(m.state));
        break;
      case "agent_text":
        setLines((prev) => {
          const last = prev[prev.length - 1];
          const seg: Seg = { mark: Number(m.mark), text: String(m.text), played: false, cut: false };
          if (last && last.speaker === "agent" && !last.closed) {
            return [...prev.slice(0, -1), { ...last, segs: [...last.segs, seg], language: (m.language as string) ?? last.language }];
          }
          return [...prev, { id: ++lineId.current, speaker: "agent", segs: [seg], text: "", language: m.language as string }];
        });
        break;
      case "transcript_interim":
        setLines((prev) => {
          const closed = prev.map((l) => (l.speaker === "agent" ? { ...l, closed: true } : l));
          const last = closed[closed.length - 1];
          if (last?.speaker === "customer" && last.pending) return [...closed.slice(0, -1), { ...last, text: String(m.text) }];
          return [...closed, { id: ++lineId.current, speaker: "customer", segs: [], text: String(m.text), pending: true }];
        });
        break;
      case "transcript_final":
        setLines((prev) => {
          const closed = prev.map((l) => (l.speaker === "agent" ? { ...l, closed: true } : l));
          const last = closed[closed.length - 1];
          const line: Line = { id: ++lineId.current, speaker: "customer", segs: [], text: String(m.text), language: m.language as string };
          if (last?.speaker === "customer" && last.pending) return [...closed.slice(0, -1), { ...line, id: last.id }];
          return [...closed, line];
        });
        break;
      case "lead_update": {
        setLead((m.lead as LeadView) ?? {});
        setQual((m.qualification as Partial<Qualification>) ?? null);
        setPending((m.pending_clarifications as Pending[]) ?? []);
        setIntent((m.intent as string) ?? null);
        const lang = (m.language as string) ?? null;
        if (lang && langRef.current && lang !== langRef.current) setSwitches((s) => s + 1);
        if (lang) langRef.current = lang;
        setLanguage(lang);
        const fc = (m.field_changes as { field: string; old: string | null; new: string | null; change_type: string; resolved: boolean }[]) ?? [];
        if (fc.length) {
          setChanges((prev) => [...prev, ...fc.map((c) => ({ field: c.field, old_value: c.old, new_value: c.new, change_type: c.change_type, resolved: c.resolved }))]);
        }
        // the last caller line gets the detected language
        if (lang) setLines((prev) => {
          const i = prev.map((l) => l.speaker).lastIndexOf("customer");
          return i < 0 ? prev : prev.map((l, j) => (j === i ? { ...l, language: lang } : l));
        });
        break;
      }
      case "call_ended":
        setEnded({ outcome: m.outcome as string, failure_reason: m.failure_reason as string, status: m.status as string });
        setPhase("ended");
        break;
      case "error":
        setError(String(m.error));
        break;
    }
  }

  function onLocal(e: LocalEvt) {
    switch (e.type) {
      case "level":
        setLevel(Math.min(1, e.rms / 6000));
        setUserSpeaking(e.speaking);
        break;
      case "played":
        setLines((prev) => prev.map((l) => (l.speaker === "agent" && l.segs.some((s) => s.mark === e.mark)
          ? { ...l, segs: l.segs.map((s) => (s.mark <= e.mark ? { ...s, played: true } : s)) } : l)));
        break;
      case "barge":
        setInterrupts((n) => n + 1);
        setLines((prev) => {
          const i = prev.map((l) => l.speaker).lastIndexOf("agent");
          if (i < 0) return prev;
          return prev.map((l, j) => (j === i ? { ...l, interrupted: true, closed: true, segs: l.segs.map((s) => (s.played ? s : { ...s, cut: true })) } : l));
        });
        break;
      case "recognizer":
        setRecog(e.state === "error" ? `Speech recognition error: ${e.detail}` : e.state === "unsupported" ? "This browser has no speech recognition. Use Chrome or Edge, or type." : null);
        break;
      case "error":
        setError(e.message);
        break;
      case "closed":
        if (e.code >= 4000) setError(e.reason || `Call socket closed (${e.code})`);
        setPhase((p) => (p === "live" || p === "connecting" ? "ended" : p));
        break;
    }
  }

  // --- actions ----------------------------------------------------------------------------------------

  async function start() {
    setError(null);
    setLines([]);
    setChanges([]);
    setPending([]);
    setLead({});
    setQual(null);
    setEnded(null);
    setLanguage(null);
    setSwitches(0);
    setInterrupts(0);
    langRef.current = null;
    setPhase("connecting");
    try {
      const created = await api<CallCreated>("/api/calls", {
        method: "POST",
        json: { channel: "browser", start: false, direction, customer_phone: phone.trim() || null },
      });
      setCallId(created.call_id);
      const vc = new VoiceClient({
        wsUrl: wsUrl(`/ws/call/${created.call_id}`),
        stt: useMic ? stt : "browser",
        tts,
        recognitionLang: recLang,
        barge,
        mic: useMic,
        agentGender: health.data?.agent?.gender ?? "female",
        onServer,
        onLocal,
      });
      client.current = vc;
      await vc.start();
      setPhase("live");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      client.current?.shutdown();
      setPhase("setup");
    }
  }

  function sendTyped(e: FormEvent) {
    e.preventDefault();
    const t = typed.trim();
    if (!t || !client.current) return;
    client.current.bargeIn();
    client.current.sendText(t);
    setTyped("");
  }

  function changeRecLang(l: string) {
    setRecLang(l);
    client.current?.setRecognitionLang(l);
  }

  // --- render ----------------------------------------------------------------------------------------

  const live = phase === "live";
  const h = health.data;

  return (
    <>
      <PageHeader
        title="Test call"
        subtitle="Talk to the agent from your browser. Everything is saved like a real call: transcript, recording, lead and summary."
        actions={live && (
          <button className="btn btn-danger" onClick={() => client.current?.hangup()}>Hang up</button>
        )}
      />

      {error && (
        <div role="alert" className="mb-4 rounded-lg border border-[color-mix(in_srgb,var(--critical)_40%,transparent)] bg-[color-mix(in_srgb,var(--critical)_8%,transparent)] px-4 py-3 text-sm">
          {error}
        </div>
      )}
      {health.error && (
        <div role="alert" className="mb-4 rounded-lg border border-line bg-surface px-4 py-3 text-sm">
          Can’t reach the backend at the configured address. Start it first: <code className="text-xs">cd backend; .venv\Scripts\python -m uvicorn app.main:app --reload</code>
        </div>
      )}

      {phase === "setup" && (
        <div className="grid gap-4 lg:grid-cols-3">
          <Card title="Call settings" className="lg:col-span-2">
            <div className="grid gap-4 sm:grid-cols-2">
              {!visitor && <label className="flex flex-col gap-1 text-sm">
                <span className="font-medium">Your phone number</span>
                <input className="input" value={phone} onChange={(e) => setPhone(e.target.value)} />
                <span className="text-xs text-muted">Call again with the same number and the agent remembers you.{" "}
                  <button type="button" className="text-accent hover:underline" onClick={() => setPhone(`+9170${Math.floor(10000000 + Math.random() * 89999999)}`)}>New caller</button>
                </span>
              </label>}
              <label className="flex flex-col gap-1 text-sm">
                <span className="font-medium">Call type</span>
                <select className="input" value={direction} onChange={(e) => setDirection(e.target.value as "inbound" | "outbound")}>
                  <option value="inbound">Inbound: you call the company</option>
                  <option value="outbound">Outbound: the agent calls you</option>
                </select>
              </label>
              <label className="flex flex-col gap-1 text-sm">
                <span className="font-medium">I’ll speak in</span>
                <select className="input" value={recLang} onChange={(e) => setRecLang(e.target.value)}>
                  <option value="en-IN">English / Hinglish (en-IN)</option>
                  <option value="hi-IN">Hindi (hi-IN)</option>
                </select>
                <span className="text-xs text-muted">For browser recognition. You can switch during the call.</span>
              </label>
              <label className="flex flex-col gap-1 text-sm">
                <span className="font-medium">Interrupting the agent</span>
                <select className="input" value={barge} onChange={(e) => setBarge(e.target.value as BargeMode)}>
                  <option value="words">When I say 2+ words (works on speakers)</option>
                  <option value="voice">As soon as I speak (use headphones)</option>
                  <option value="off">Never</option>
                </select>
              </label>
              <label className="flex flex-col gap-1 text-sm">
                <span className="font-medium">Speech recognition</span>
                <select className="input" value={stt} onChange={(e) => setStt(e.target.value as "browser" | "server")}>
                  <option value="browser">Browser (free, Chrome/Edge)</option>
                  <option value="server" disabled={h?.stt !== "deepgram"}>Server: Deepgram{h?.stt !== "deepgram" ? " (no key set)" : ""}</option>
                </select>
              </label>
              <label className="flex flex-col gap-1 text-sm">
                <span className="font-medium">Agent voice</span>
                <select className="input" value={tts} onChange={(e) => setTts(e.target.value as "server" | "browser")}>
                  <option value="browser">Browser voice (free)</option>
                  <option value="server" disabled={!h || h.tts === "browser"}>Server: {h && h.tts !== "browser" ? h.tts : "Sarvam / ElevenLabs (no key set)"}</option>
                </select>
              </label>
            </div>
            <label className="mt-4 flex items-center gap-2 text-sm">
              <input type="checkbox" checked={useMic} onChange={(e) => setUseMic(e.target.checked)} />
              Use my microphone (untick to type your side of the call)
            </label>
            {useMic && stt === "browser" && !srSupported && (
              <p className="mt-2 text-sm text-critical-ink">This browser has no speech recognition. Use Chrome or Edge, or untick the microphone and type.</p>
            )}
            <div className="mt-5 flex items-center gap-3">
              <button className="btn btn-primary px-5 py-2.5 text-base" onClick={start} disabled={!!health.error}>
                <span aria-hidden>☏</span> Start call
              </button>
              <span className="text-xs text-muted">
                Brain:{" "}
                {h
                  ? h.brain === "mock"
                    ? "offline rule-based (no API key)"
                    : h.llm_model
                      ? `${h.brain} (${h.llm_model})`
                      : h.brain
                  : "…"}
              </span>
            </div>
          </Card>
          <Card title="Things to try">
            <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed">
              <li>“Hi, I’m Rahul. I want a 2BHK in Pune, budget 60 lakh.”</li>
              <li>Switch language: “Actually mujhe 3BHK chahiye, budget thoda badha sakte hain.”</li>
              <li>Contradict yourself: give a budget of 80 lakh later, then answer the agent’s check.</li>
              <li>Ask something off-topic, like the cricket score.</li>
              <li>Talk over the agent while it’s speaking.</li>
              <li>Stay quiet for 7 seconds.</li>
              <li>{visitor ? "Call again from this browser: the agent remembers you." : "Call again with the same number: the agent remembers you."}</li>
            </ul>
          </Card>
        </div>
      )}

      {phase !== "setup" && (
        <div className="grid gap-4 xl:grid-cols-3">
          <div className="space-y-4 xl:col-span-2">
            <Card pad={false}>
              <div className="flex flex-wrap items-center gap-4 border-b border-line px-4 py-3">
                <AgentOrb name={health.data?.agent?.name ?? "Agent"} state={phase === "connecting" ? "connecting" : phase === "ended" ? "ended" : agentState} />
                <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2 text-sm">
                  {language && <Badge tone="accent">{LANG_LABEL[language] ?? language}</Badge>}
                  {switches > 0 && <Badge>{switches} language switch{switches > 1 ? "es" : ""}</Badge>}
                  {intent && <Badge>Intent: {intent.replace(/_/g, " ")}</Badge>}
                  {interrupts > 0 && <Badge>✂ {interrupts} interruption{interrupts > 1 ? "s" : ""}</Badge>}
                </div>
                {useMic && live && (
                  <div className="flex items-center gap-3">
                    <MicMeter level={muted ? 0 : level} speaking={userSpeaking && !muted} />
                    <button className="btn py-1 text-xs" onClick={() => { setMuted(!muted); client.current?.setMuted(!muted); }} aria-pressed={muted}>
                      {muted ? "Unmute" : "Mute"}
                    </button>
                    {stt === "browser" && (
                      <select className="input py-1 text-xs" value={recLang} onChange={(e) => changeRecLang(e.target.value)} aria-label="Recognition language">
                        <option value="en-IN">en-IN</option>
                        <option value="hi-IN">hi-IN</option>
                      </select>
                    )}
                  </div>
                )}
              </div>
              {recog && <p className="border-b border-line px-4 py-2 text-sm text-critical-ink">{recog}</p>}
              <div ref={scroller} className="h-[480px] overflow-y-auto px-4 py-4" aria-live="polite">
                {lines.length === 0 && <p className="py-20 text-center text-sm text-muted">{phase === "connecting" ? "Connecting…" : "The agent will speak first."}</p>}
                <ol className="space-y-3">
                  {lines.map((l) => (
                    <TranscriptBubble key={l.id} line={l} agentName={health.data?.agent?.name ?? "Agent"} />
                  ))}
                </ol>
              </div>
              <form onSubmit={sendTyped} className="flex gap-2 border-t border-line px-4 py-3">
                <input
                  className="input flex-1"
                  value={typed}
                  onChange={(e) => setTyped(e.target.value)}
                  placeholder={live ? "Type instead of speaking…" : "Call ended"}
                  disabled={!live}
                  aria-label="Type a reply"
                />
                <button className="btn" disabled={!live || !typed.trim()}>Send</button>
              </form>
            </Card>

            {phase === "ended" && (
              <Card title="Call ended">
                <div className="flex flex-wrap items-center gap-3">
                  {ended?.failure_reason ? (
                    <Badge tone="bad">✕ {label(FAILURE_LABEL, ended.failure_reason)}</Badge>
                  ) : ended?.outcome ? (
                    <Badge tone={ended.outcome === "qualified" ? "good" : "neutral"}>{label(OUTCOME_LABEL, ended.outcome)}</Badge>
                  ) : (
                    <Badge>Disconnected</Badge>
                  )}
                  {callId && !visitor && <Link href={`/calls/${callId}`} className="btn">View call, recording &amp; summary →</Link>}
                  <button className="btn btn-primary" onClick={() => setPhase("setup")}>New call</button>
                </div>
              </Card>
            )}
          </div>

          <div className="space-y-4">
            <Card title="Lead (live)">
              <LeadFields lead={lead} />
              <div className="mt-4 border-t border-line pt-4">
                <QualificationPanel q={qual} />
              </div>
            </Card>
            {pending.length > 0 && (
              <Card title="Waiting to clarify">
                <ul className="space-y-2 text-sm">
                  {pending.map((p) => (
                    <li key={p.field}>
                      <span className="font-medium">{label(FIELD_LABEL, p.field)}</span>: was <span className="text-muted">{p.previous}</span>, now <span className="text-muted">{p.new}</span>
                      <span className="text-xs text-faint"> · open {p.times_asked} turn{p.times_asked === 1 ? "" : "s"} (stored as unconfirmed after 2)</span>
                    </li>
                  ))}
                </ul>
              </Card>
            )}
            <Card title="What changed">
              <ChangeList changes={changes} />
            </Card>
          </div>
        </div>
      )}
    </>
  );
}

function TranscriptBubble({ line: l, agentName }: { line: Line; agentName: string }) {
  const agent = l.speaker === "agent";
  return (
    <li className={`flex ${agent ? "justify-start" : "justify-end"}`}>
      <div className={`max-w-[85%] ${agent ? "" : "text-right"}`}>
        <div className={`mb-0.5 flex gap-1.5 text-xs text-muted ${agent ? "" : "justify-end"}`}>
          <span className="font-medium">{agent ? agentName : "You"}</span>
          {l.language && <span>· {LANG_LABEL[l.language] ?? l.language}</span>}
        </div>
        <div className={`inline-block rounded-2xl px-3.5 py-2 text-left text-[15px] leading-relaxed ${agent ? "rounded-tl-sm bg-agent" : "rounded-tr-sm bg-caller"} ${l.pending ? "italic text-muted" : ""}`}>
          {agent
            ? l.segs.map((s, i) => (
                <span key={s.mark} className={s.cut ? "text-faint line-through decoration-1" : ""} title={s.cut ? "Not heard: you interrupted" : undefined}>
                  {i > 0 && " "}
                  {s.text}
                </span>
              ))
            : l.text}
          {l.interrupted && <span className="ml-1.5 whitespace-nowrap text-xs font-medium text-critical-ink">✂ interrupted</span>}
        </div>
      </div>
    </li>
  );
}

function AgentOrb({ state, name }: { state: string; name: string }) {
  const text: Record<string, string> = {
    connecting: "Connecting…",
    listening: "Listening",
    thinking: "Thinking…",
    speaking: "Speaking",
    ended: "Call ended",
  };
  const color = state === "speaking" ? "bg-accent" : state === "thinking" ? "bg-[var(--warning)]" : state === "ended" ? "bg-line-strong" : "bg-good";
  return (
    <div className="flex items-center gap-2.5" role="status" aria-live="polite">
      <span className={`inline-block h-3.5 w-3.5 rounded-full ${color} ${state === "speaking" ? "pulse" : ""}`} aria-hidden />
      <span className="text-sm font-medium">{name} · {text[state] ?? state}</span>
    </div>
  );
}

function MicMeter({ level, speaking }: { level: number; speaking: boolean }) {
  const bars = 8;
  return (
    <div className="flex h-5 items-end gap-0.5" aria-label={speaking ? "You are speaking" : "Microphone level"} role="img">
      {Array.from({ length: bars }, (_, i) => (
        <span
          key={i}
          className={`w-1 rounded-sm ${level * bars > i ? (speaking ? "bg-good" : "bg-faint") : "bg-surface-2"}`}
          style={{ height: `${30 + (i / bars) * 70}%` }}
        />
      ))}
    </div>
  );
}
