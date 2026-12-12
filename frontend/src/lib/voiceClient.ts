// Browser side of a voice call (/ws/call/{id}). Handles the microphone, playback of the
// agent's audio (server TTS) or the browser's own voice (speechSynthesis), browser speech
// recognition (Web Speech API), client-side voice activity detection and barge-in.

export type SttMode = "browser" | "server";
export type TtsMode = "server" | "browser";
export type BargeMode = "voice" | "words" | "off";

export interface VoiceOptions {
  wsUrl: string;
  stt: SttMode;
  tts: TtsMode;
  recognitionLang: string; // en-IN | hi-IN
  barge: BargeMode;
  mic: boolean; // false = type replies only
  agentGender?: "female" | "male"; // picks a matching browser voice
  onServer: (msg: ServerMsg) => void;
  onLocal: (evt: LocalEvt) => void;
}

export type ServerMsg = { type: string; [k: string]: unknown };

export type LocalEvt =
  | { type: "level"; rms: number; speaking: boolean }
  | { type: "agent_audio"; playing: boolean }
  | { type: "played"; mark: number }
  | { type: "barge"; mark: number | null }
  | { type: "recognizer"; state: "listening" | "stopped" | "unsupported" | "error"; detail?: string }
  | { type: "closed"; code: number; reason: string }
  | { type: "error"; message: string };

interface Segment {
  mark: number;
  start: number; // AudioContext time
  end: number;
  ended: boolean; // audio_end received
  timer?: ReturnType<typeof setTimeout>;
}

// Minimal typings for the Web Speech API (not in lib.dom for all TS versions).
interface SpeechRecognitionAlt { transcript: string; confidence: number }
interface SpeechRecognitionRes { isFinal: boolean; length: number; [i: number]: SpeechRecognitionAlt }
interface SpeechRecognitionEvt { resultIndex: number; results: { length: number; [i: number]: SpeechRecognitionRes } }
interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((e: SpeechRecognitionEvt) => void) | null;
  onend: (() => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onstart: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

export function speechRecognitionSupported(): boolean {
  if (typeof window === "undefined") return false;
  const w = window as unknown as Record<string, unknown>;
  return !!(w.SpeechRecognition || w.webkitSpeechRecognition);
}

const words = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}\s]/gu, " ").split(/\s+/).filter(Boolean);

export class VoiceClient {
  private ws: WebSocket | null = null;
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private worklet: AudioWorkletNode | null = null;
  private sources = new Set<AudioBufferSourceNode>();
  private nextTime = 0;
  private segments = new Map<number, Segment>();
  private recog: SpeechRecognitionLike | null = null;
  private recogWanted = false;
  private utterances = new Map<number, { u: SpeechSynthesisUtterance; chars: number; started: boolean; cancelled: boolean }>();
  private speakingMark: number | null = null;
  private recentAgentText: string[] = [];
  private closed = false;
  private muted = false;

  // VAD state
  private noiseFloor = 300;
  private above = 0;
  private below = 0;
  private userSpeaking = false;
  private lastLevelEmit = 0;

  constructor(private o: VoiceOptions) {}

  // --- lifecycle ---------------------------------------------------------------------------------

  async start(): Promise<void> {
    this.ctx = new AudioContext();
    await this.ctx.resume();
    if (this.o.mic) await this.startMic();
    await this.connect();
    if (this.o.mic && this.o.stt === "browser") this.startRecognition();
  }

  private async startMic(): Promise<void> {
    if (!this.ctx) return;
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
    } catch (e) {
      throw new Error(`Microphone not available: ${e instanceof Error ? e.message : e}. Allow microphone access, or type your replies instead.`);
    }
    await this.ctx.audioWorklet.addModule("/mic-worklet.js");
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.worklet = new AudioWorkletNode(this.ctx, "mic-capture", { processorOptions: { targetRate: 16000 } });
    const sink = this.ctx.createGain();
    sink.gain.value = 0; // keeps the worklet pulled without playing the mic back
    src.connect(this.worklet).connect(sink).connect(this.ctx.destination);
    this.worklet.port.onmessage = (e: MessageEvent<{ pcm: ArrayBuffer; rms: number }>) => this.onMicFrame(e.data.pcm, e.data.rms);
  }

  private connect(): Promise<void> {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(this.o.wsUrl);
      ws.binaryType = "arraybuffer";
      this.ws = ws;
      ws.onopen = () => {
        ws.send(JSON.stringify({ type: "start", stt: this.o.stt, tts: this.o.tts }));
        resolve();
      };
      ws.onerror = () => reject(new Error("Could not connect to the call socket."));
      ws.onclose = (e) => {
        this.o.onLocal({ type: "closed", code: e.code, reason: e.reason });
        this.finish();
      };
      ws.onmessage = (m) => {
        if (typeof m.data === "string") this.onJson(JSON.parse(m.data));
        else this.onAudio(m.data as ArrayBuffer);
      };
    });
  }

  hangup(): void {
    this.send({ type: "hangup" });
  }

  /** Let the last words play out, then stop everything. */
  finish(): void {
    this.recogWanted = false;
    try { this.recog?.stop(); } catch { /* already stopped */ }
    const started = performance.now();
    const tick = () => {
      if (this.closed) return;
      if (!this.agentTalking() || performance.now() - started > 20000) this.shutdown();
      else setTimeout(tick, 200);
    };
    tick();
  }

  /** Stop everything locally (on page leave, or once the call has finished). */
  shutdown(): void {
    if (this.closed) return;
    this.closed = true;
    this.recogWanted = false;
    try { this.recog?.abort(); } catch { /* already stopped */ }
    this.stopPlayback();
    if (typeof speechSynthesis !== "undefined") speechSynthesis.cancel();
    this.stream?.getTracks().forEach((t) => t.stop());
    this.worklet?.disconnect();
    this.ctx?.close().catch(() => {});
    if (this.ws && this.ws.readyState <= 1) this.ws.close();
  }

  setMuted(m: boolean) {
    this.muted = m;
    if (m && this.userSpeaking) {
      this.userSpeaking = false;
      this.send({ type: "speech_ended" });
    }
  }

  setRecognitionLang(lang: string) {
    this.o.recognitionLang = lang;
    if (this.recog) {
      this.recog.lang = lang;
      try { this.recog.stop(); } catch { /* restarts in onend */ }
    }
  }

  setBargeMode(mode: BargeMode) {
    this.o.barge = mode;
  }

  sendText(text: string) {
    this.send({ type: "text_input", text });
  }

  private send(msg: object) {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  // --- microphone + VAD --------------------------------------------------------------------------

  private onMicFrame(pcm: ArrayBuffer, rms: number) {
    if (this.closed) return;
    if (this.muted) {
      if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(new ArrayBuffer(pcm.byteLength)); // keep the timeline going
      return;
    }
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(pcm);

    const agentTalking = this.agentTalking();
    if (!this.userSpeaking && !agentTalking) {
      // Track background noise only while nobody talks.
      this.noiseFloor = this.noiseFloor * 0.97 + Math.min(rms, this.noiseFloor * 3) * 0.03;
    }
    const threshold = Math.max(550, this.noiseFloor * 3) * (agentTalking ? 2.2 : 1);
    if (rms > threshold) {
      this.above++;
      this.below = 0;
      const needed = agentTalking ? 12 : 6; // 240 ms / 120 ms of speech
      if (!this.userSpeaking && this.above >= needed) {
        this.userSpeaking = true;
        if (agentTalking && this.o.barge === "voice") this.bargeIn();
        this.send({ type: "speech_started" });
      }
    } else {
      this.above = 0;
      if (this.userSpeaking && ++this.below >= 30) { // 600 ms quiet
        this.userSpeaking = false;
        this.send({ type: "speech_ended" });
      }
    }
    const now = performance.now();
    if (now - this.lastLevelEmit > 66) {
      this.lastLevelEmit = now;
      this.o.onLocal({ type: "level", rms, speaking: this.userSpeaking });
    }
  }

  // --- browser speech recognition ----------------------------------------------------------------

  private startRecognition() {
    const w = window as unknown as Record<string, new () => SpeechRecognitionLike>;
    const Ctor = w.SpeechRecognition || w.webkitSpeechRecognition;
    if (!Ctor) {
      this.o.onLocal({ type: "recognizer", state: "unsupported" });
      return;
    }
    const r = new Ctor();
    r.continuous = true;
    r.interimResults = true;
    r.maxAlternatives = 1;
    r.lang = this.o.recognitionLang;
    r.onstart = () => this.o.onLocal({ type: "recognizer", state: "listening" });
    r.onresult = (e) => {
      let interim = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const res = e.results[i];
        const text = res[0].transcript.trim();
        if (!text) continue;
        if (res.isFinal) {
          if (this.isEcho(text)) continue;
          this.send({ type: "transcript_final", text, confidence: res[0].confidence || 0.9 });
        } else {
          interim += (interim ? " " : "") + text;
        }
      }
      if (interim && !this.isEcho(interim)) {
        if (this.agentTalking() && this.o.barge !== "off" && words(interim).length >= 2) this.bargeIn();
        this.send({ type: "transcript_interim", text: interim });
      }
    };
    r.onerror = (e) => {
      if (e.error === "no-speech" || e.error === "aborted") return;
      this.o.onLocal({ type: "recognizer", state: "error", detail: e.error });
      if (e.error === "not-allowed" || e.error === "service-not-allowed") this.recogWanted = false;
    };
    r.onend = () => {
      // Chrome ends recognition after a pause or ~60 s; keep it going for the whole call.
      if (this.recogWanted && !this.closed) {
        try { r.start(); } catch { setTimeout(() => this.recogWanted && r.start(), 300); }
      } else {
        this.o.onLocal({ type: "recognizer", state: "stopped" });
      }
    };
    this.recog = r;
    this.recogWanted = true;
    r.start();
  }

  /** Recognized text that is mostly the agent's own recent words (speaker echo). */
  private isEcho(text: string): boolean {
    if (!this.agentTalking() && this.recentAgentText.length === 0) return false;
    const heard = words(text);
    if (heard.length === 0) return true;
    const agent = new Set(words(this.recentAgentText.join(" ")));
    const overlap = heard.filter((w) => agent.has(w)).length / heard.length;
    return this.agentTalking() ? overlap >= 0.6 : overlap >= 0.85 && heard.length >= 3;
  }

  // --- agent audio (server TTS) ------------------------------------------------------------------

  private onAudio(buf: ArrayBuffer) {
    if (!this.ctx || this.closed) return;
    const mark = new DataView(buf).getUint32(0, true);
    const pcm = new Int16Array(buf, 4);
    if (!pcm.length) return;
    const audio = this.ctx.createBuffer(1, pcm.length, 16000);
    const ch = audio.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
    const node = this.ctx.createBufferSource();
    node.buffer = audio;
    node.connect(this.ctx.destination);
    const at = Math.max(this.ctx.currentTime + 0.04, this.nextTime);
    node.start(at);
    this.nextTime = at + audio.duration;
    this.sources.add(node);
    node.onended = () => {
      this.sources.delete(node);
      if (this.sources.size === 0) this.o.onLocal({ type: "agent_audio", playing: false });
    };
    let seg = this.segments.get(mark);
    if (!seg) {
      seg = { mark, start: at, end: this.nextTime, ended: false };
      this.segments.set(mark, seg);
    }
    seg.end = this.nextTime;
    this.o.onLocal({ type: "agent_audio", playing: true });
  }

  private onAudioEnd(mark: number) {
    // Browser voice: the utterance acknowledges itself when it finishes speaking.
    if (this.utterances.has(mark)) return;
    const seg = this.segments.get(mark);
    if (!seg || !this.ctx) {
      this.ackMark(mark);
      return;
    }
    seg.ended = true;
    const ms = Math.max(0, (seg.end - this.ctx.currentTime) * 1000);
    seg.timer = setTimeout(() => this.ackMark(mark), ms);
  }

  private ackMark(mark: number) {
    this.segments.delete(mark);
    this.send({ type: "playback_mark", mark });
    this.o.onLocal({ type: "played", mark });
  }

  private stopPlayback() {
    for (const s of this.sources) {
      try { s.stop(); } catch { /* not started */ }
    }
    this.sources.clear();
    for (const seg of this.segments.values()) clearTimeout(seg.timer);
    this.segments.clear();
    this.nextTime = 0;
    this.o.onLocal({ type: "agent_audio", playing: false });
  }

  private currentAudioMark(): { mark: number; played_ms: number } | null {
    if (!this.ctx) return null;
    const now = this.ctx.currentTime;
    const segs = [...this.segments.values()].sort((a, b) => a.start - b.start);
    for (const s of segs) {
      if (now < s.end) return { mark: s.mark, played_ms: Math.max(0, Math.round((now - s.start) * 1000)) };
    }
    return null;
  }

  // --- agent voice (browser TTS) -----------------------------------------------------------------

  private voiceCache = new Map<string, SpeechSynthesisVoice | undefined>();

  /** The most human-sounding installed voice for this language and the salesperson's gender. */
  private pickVoice(lang: string): SpeechSynthesisVoice | undefined {
    const voices = speechSynthesis.getVoices();
    const key = `${lang}:${voices.length}`;
    if (this.voiceCache.has(key)) return this.voiceCache.get(key);
    const best = rankVoices(voices, lang === "hi" ? "hi" : "en", this.o.agentGender ?? "female")[0];
    this.voiceCache.set(key, best);
    return best;
  }

  private speak(mark: number, text: string, language: string) {
    if (typeof speechSynthesis === "undefined") {
      this.ackMark(mark);
      return;
    }
    const u = new SpeechSynthesisUtterance(text);
    const voice = this.pickVoice(language);
    if (voice) u.voice = voice;
    u.lang = voice?.lang ?? (language === "hi" ? "hi-IN" : "en-IN");
    u.rate = /natural|neural|online/i.test(voice?.name ?? "") ? 1.0 : 0.95; // older voices sound less clipped a bit slower
    const entry = { u, chars: 0, started: false, cancelled: false };
    this.utterances.set(mark, entry);
    u.onstart = () => {
      entry.started = true;
      this.speakingMark = mark;
      this.o.onLocal({ type: "agent_audio", playing: true });
    };
    u.onboundary = (e) => { entry.chars = e.charIndex; };
    // Chrome sometimes never fires onend for long utterances; don't let that wedge the call.
    const guard = setTimeout(() => done(), 4000 + text.length * 120);
    const done = () => {
      clearTimeout(guard);
      if (!this.utterances.has(mark)) return;
      this.utterances.delete(mark);
      if (this.speakingMark === mark) this.speakingMark = null;
      if (!entry.cancelled) this.ackMark(mark);
      if (this.utterances.size === 0) this.o.onLocal({ type: "agent_audio", playing: false });
    };
    u.onend = done;
    u.onerror = done;
    speechSynthesis.speak(u);
  }

  private stopSpeech() {
    for (const e of this.utterances.values()) e.cancelled = true;
    this.utterances.clear();
    this.speakingMark = null;
    speechSynthesis.cancel();
  }

  // --- barge-in -------------------------------------------------------------------------------------

  agentTalking(): boolean {
    const audio = !!this.ctx && this.nextTime > this.ctx.currentTime;
    return audio || this.utterances.size > 0;
  }

  /** The caller started talking over the agent: stop at once and tell the server what was heard. */
  bargeIn() {
    if (!this.agentTalking()) return;
    let msg: Record<string, unknown> = { type: "barge_in" };
    if (this.utterances.size > 0) {
      const mark = this.speakingMark ?? Math.min(...this.utterances.keys());
      const entry = this.utterances.get(mark);
      msg = { ...msg, mark, played_chars: entry?.started ? entry.chars : 0 };
      this.stopSpeech();
    } else {
      const cur = this.currentAudioMark();
      if (cur) msg = { ...msg, ...cur };
      this.stopPlayback();
    }
    this.send(msg);
    this.o.onLocal({ type: "barge", mark: (msg.mark as number) ?? null });
  }

  // --- server messages ------------------------------------------------------------------------------

  private onJson(msg: ServerMsg) {
    switch (msg.type) {
      case "agent_text":
      case "speak":
        this.recentAgentText = [...this.recentAgentText, String(msg.text)].slice(-3);
        if (msg.type === "speak") this.speak(Number(msg.mark), String(msg.text), String(msg.language ?? "en"));
        break;
      case "audio_end":
        this.onAudioEnd(Number(msg.mark));
        break;
      case "clear_audio":
        this.stopPlayback();
        if (this.utterances.size) this.stopSpeech();
        break;
      case "transcript_final":
        this.recentAgentText = [];
        break;
      case "call_ended":
        this.finish();
        break;
    }
    this.o.onServer(msg);
  }
}

// --- browser voice choice ------------------------------------------------------------------------

// Known voice names by gender (Edge neural, Windows, Google, macOS/iOS). Anything else is "unknown".
const FEMALE = /neerja|swara|ananya|aarohi|kavya|heera|kalpana|lekha|veena|female|zira|aria|jenny|sonia|libby|natasha|samantha|karen|moira|tessa|google हिन्दी|google uk english female|google us english/i;
const MALE = /prabhat|madhur|aarav|kunal|ravi|hemant|rishi|male|david|guy|ryan|william|daniel|alex|fred/i;

/** Ranks voices: right language only; then matching gender, natural/neural quality, Indian accent.
 *  A wrong-gender voice is used only when the browser has no other voice for the language. */
export function rankVoices(voices: SpeechSynthesisVoice[], lang: "en" | "hi", gender: "female" | "male") {
  const score = (v: SpeechSynthesisVoice) => {
    const l = v.lang.replace("_", "-").toLowerCase();
    if (lang === "hi" ? !l.startsWith("hi") : !l.startsWith("en")) return -Infinity;
    let s = 0;
    if (/natural|neural|online|enhanced|premium/i.test(v.name)) s += 40; // human-like voices
    else if (/^google/i.test(v.name)) s += 25; // Chrome's network voices
    const isF = /female/i.test(v.name) || (FEMALE.test(v.name) && !/\bmale\b/i.test(v.name));
    const isM = !isF && MALE.test(v.name);
    if ((gender === "female" && isF) || (gender === "male" && isM)) s += 30;
    else if ((gender === "female" && isM) || (gender === "male" && isF)) s -= 50; // never the wrong gender if avoidable
    if (l.endsWith("-in")) s += 15;
    return s;
  };
  return voices.map((v) => [score(v), v] as const).filter(([s]) => s > -Infinity)
    .sort((a, b) => b[0] - a[0]).map(([, v]) => v);
}
