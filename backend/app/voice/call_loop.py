"""The real-time voice loop for one call.

    caller audio -> STT -> utterance queue -> CallSession turn (Claude) -> sentence chunker
                 -> TTS -> transport (browser WebSocket or Twilio)

States: listening -> thinking -> speaking -> listening.

- Barge-in: speech while the agent is speaking (client VAD message, STT SpeechStarted, an
  interim transcript, or server VAD) stops playback at once: pending TTS is dropped, the client
  buffer is cleared, the recording is cut, and the agent's turn is trimmed to the words actually
  heard. The LLM turn itself is allowed to finish so the details the caller gave are not lost.
- Silence: no caller activity for `silence_timeout_s` while listening -> a reprompt; after
  `max_silence_reprompts` the call ends with SILENCE_TIMEOUT.
- Turns run one at a time from a queue, so a caller speaking while the agent is still thinking
  is handled right after the current turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.agent.language import detect_language
from app.agent.orchestrator import CallEndedError, CallSession, TurnOutcome
from app.config import Settings
from app.db.models import Call
from app.db.session import session_factory
from app.services.events import EventBus
from app.voice.chunker import SentenceChunker
from app.voice.recorder import CallRecorder
from app.voice.stt import STTEvent, STTStream
from app.voice.tts import TTSChain, TTSError
from app.voice.vad import EnergyVAD

log = logging.getLogger(__name__)

CLIENT_TTS_MS_PER_CHAR = 65  # playback estimate for browser speechSynthesis


class Transport(Protocol):
    supports_client_tts: bool

    async def send_json(self, msg: dict[str, Any]) -> None: ...

    async def send_audio(self, mark: int, pcm: bytes) -> None: ...

    async def end_segment(self, mark: int, duration_ms: int) -> None: ...

    async def clear(self) -> None: ...


@dataclass
class Segment:
    mark: int
    text: str
    duration_ms: int = 0
    first_sent: float | None = None
    done_sending: bool = False
    acked: bool = False
    acked_at: float | None = None


class Speaker:
    """Speaks one agent turn: receives streamed reply text, chunks it into sentences, runs TTS
    and sends audio. Knows which segments have been played, for barge-in."""

    def __init__(self, call: VoiceCall) -> None:
        self.call = call
        self.chunker = SentenceChunker()
        self.queue: asyncio.Queue[str | None] = asyncio.Queue()
        self.segments: list[Segment] = []
        self.cancelled = False
        self.turn_running = False
        self.first_audio_at: float | None = None
        self._task: asyncio.Task | None = None
        self._played = asyncio.Event()

    def _ensure_task(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def feed(self, delta: str) -> None:
        if self.cancelled:
            return
        for sentence in self.chunker.feed(delta):
            self._ensure_task()
            self.queue.put_nowait(sentence)

    async def say_now(self, text: str) -> None:
        """A whole line at once (filler, reprompt, greeting)."""
        await self.feed(text + " ")

    async def finish(self) -> None:
        for rest in self.chunker.flush():
            if not self.cancelled:
                self._ensure_task()
                self.queue.put_nowait(rest)
        if self._task is not None:
            self.queue.put_nowait(None)
            await self._task

    async def _loop(self) -> None:
        while (text := await self.queue.get()) is not None:
            if self.cancelled:
                continue
            try:
                await self._speak(text)
            except Exception:  # noqa: BLE001 - never kill the call over one sentence
                log.exception("speaking a segment failed")

    async def _speak(self, text: str) -> None:
        call = self.call
        seg = Segment(mark=call.next_mark(), text=text)
        self.segments.append(seg)
        lang = detect_language(text) if re.search(r"[ऀ-ॿ]", text) else call.session.lang.current
        call.set_state("speaking")
        await call.transport.send_json({"type": "agent_text", "mark": seg.mark, "text": text, "language": lang})
        sent_audio = False
        if call.tts is not None and call.tts.providers:
            try:
                async for provider, pcm in call.tts.synthesize(text, lang):
                    if self.cancelled:
                        break
                    if seg.first_sent is None:
                        seg.first_sent = time.monotonic()
                        self._note_first_audio(provider)
                    await call.transport.send_audio(seg.mark, pcm)
                    if call.recorder:
                        call.recorder.add_agent(pcm)
                    seg.duration_ms += int(len(pcm) / 2 * 1000 / call.sample_rate)
                    sent_audio = True
            except TTSError as e:
                await call.session.log_event("tts_error", error=str(e)[:300])
        if not sent_audio and not self.cancelled:
            if call.transport.supports_client_tts and (call.tts is None or call.tts.allow_client_tts):
                seg.first_sent = time.monotonic()
                self._note_first_audio("browser")
                seg.duration_ms = len(text) * CLIENT_TTS_MS_PER_CHAR
                await call.transport.send_json({"type": "speak", "mark": seg.mark, "text": text, "language": lang})
            else:
                seg.acked = True  # nothing could be played; don't wait for it
        seg.done_sending = True
        if not self.cancelled and not seg.acked:
            await call.transport.end_segment(seg.mark, seg.duration_ms)

    def _note_first_audio(self, provider: str) -> None:
        if self.first_audio_at is None:
            self.first_audio_at = time.monotonic()
            self.call.tts_used = provider

    # --- playback tracking -----------------------------------------------------------------------

    def ack(self, mark: int) -> None:
        for seg in self.segments:
            if seg.mark <= mark and not seg.acked:
                seg.acked = True
                seg.acked_at = time.monotonic()
        if self.segments and all(s.acked for s in self.segments):
            self._played.set()

    def heard_text(self, mark: int | None = None, played_ms: int | None = None, played_chars: int | None = None) -> str:
        """The words the caller heard before interrupting: fully played segments plus the
        played part of the current one (from the client's report, or estimated by time)."""
        heard: list[str] = []
        prev_end: float | None = None
        for seg in self.segments:
            if seg.acked and (mark is None or seg.mark != mark):
                heard.append(seg.text)
                prev_end = seg.acked_at
                continue
            if seg.first_sent is None:
                break
            if played_chars is not None:
                cut = played_chars
            else:
                if played_ms is None:
                    started = max(seg.first_sent, prev_end or 0)
                    played_ms = int((time.monotonic() - started) * 1000)
                frac = min(1.0, played_ms / seg.duration_ms) if seg.duration_ms else 0.0
                cut = int(len(seg.text) * frac)
            partial = seg.text[:cut]
            if cut < len(seg.text):
                partial = partial.rsplit(" ", 1)[0] if " " in partial else ""
            if partial:
                heard.append(partial)
            break
        return " ".join(heard).strip()

    async def wait_played(self) -> None:
        pending = [s for s in self.segments if not s.acked]
        if not pending:
            return
        now = time.monotonic()
        remaining_ms = 0
        for s in pending:
            started = s.first_sent or now
            remaining_ms += max(0, s.duration_ms - int((now - started) * 1000)) if s is pending[0] else s.duration_ms
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(remaining_ms / 1000 + 1.5):
                await self._played.wait()

    def cancel(self) -> None:
        self.cancelled = True
        self._played.set()


@dataclass
class Job:
    kind: str  # utterance | silence | say
    text: str = ""
    confidence: float | None = None
    language: str | None = None
    start_ms: int | None = None
    end_ms: int | None = None
    received_at: float = field(default_factory=time.monotonic)


class VoiceCall:
    def __init__(
        self,
        session: CallSession,
        transport: Transport,
        stt: STTStream,
        tts: TTSChain | None,
        settings: Settings,
        bus: EventBus,
        *,
        on_ended: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.session = session
        self.transport = transport
        self.stt = stt
        self.tts = tts
        self.settings = settings
        self.bus = bus
        self.sample_rate = settings.sample_rate
        self.recorder = CallRecorder(self.sample_rate) if settings.record_audio else None
        self.vad = EnergyVAD(self.sample_rate, settings.vad_energy_threshold, settings.vad_min_speech_ms, settings.vad_hangover_ms)
        self.jobs: asyncio.Queue[Job] = asyncio.Queue()
        self.state = "listening"
        self.speaker: Speaker | None = None
        self.pending_barge: str | None = None
        self.caller_speaking = False
        self.last_activity = time.monotonic()
        self.closed = asyncio.Event()
        self.tts_used: str | None = None
        self._mark = 0
        self._tasks: list[asyncio.Task] = []
        self._shutdown_done = False
        self._on_ended = on_ended

    # --- small helpers -------------------------------------------------------------------------

    def next_mark(self) -> int:
        self._mark += 1
        return self._mark

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.vad.set_echo_guard(state == "speaking")
            asyncio.get_running_loop().create_task(self._send_quiet({"type": "state", "state": state}))
            self.bus.publish({"type": "call_state", "call_id": self.session.call_id, "state": state})

    async def _send_quiet(self, msg: dict[str, Any]) -> None:
        with contextlib.suppress(Exception):
            await self.transport.send_json(msg)

    # --- lifecycle -------------------------------------------------------------------------------

    async def run(self) -> None:
        """Start STT, greet, then serve jobs until the call ends."""
        try:
            await self.stt.start(self.on_stt)
        except Exception as e:  # noqa: BLE001
            log.exception("STT failed to start")
            await self.session.log_event("stt_error", error=str(e)[:300])
            await self._end_call(failure_reason="STT_ERROR")
            return
        await self.transport.send_json({
            "type": "ready", "call_id": self.session.call_id, "stt": self.stt.name,
            "tts": self.tts.name if self.tts else "browser", "sample_rate": self.sample_rate,
            "agent": {"name": self.settings.agent_name, "gender": self.settings.agent_gender},
        })
        greeting = await self.session.start()
        self.jobs.put_nowait(Job("say", text=greeting))
        self._tasks = [asyncio.create_task(self._worker()), asyncio.create_task(self._silence_watchdog())]
        await self.closed.wait()

    async def _worker(self) -> None:
        while not self.closed.is_set():
            job = await self.jobs.get()
            if self.session.ended:
                break
            try:
                await self._run_job(job)
            except CallEndedError:
                break
            except Exception:  # noqa: BLE001
                log.exception("voice job failed")
                await self.session.log_event("error", where="voice_job", kind=job.kind)
            if self.session.ended:
                await self._after_end()
                break

    async def _run_job(self, job: Job) -> None:
        speaker = Speaker(self)
        self.speaker = speaker
        if job.kind != "say":
            self.set_state("thinking")
        outcome: TurnOutcome | None = None
        speaker.turn_running = True
        try:
            if job.kind == "say":
                await speaker.say_now(job.text)
            elif job.kind == "silence":
                outcome = await self.session.handle_silence()
                await speaker.say_now(outcome.reply)
            else:
                await self._send_quiet({"type": "transcript_final", "text": job.text, "language": job.language})
                outcome = await self.session.handle_customer_text(
                    job.text, language=job.language, confidence=job.confidence,
                    start_ms=job.start_ms, end_ms=job.end_ms,
                    on_reply=speaker.feed, on_filler=speaker.say_now,
                )
        finally:
            speaker.turn_running = False
        await speaker.finish()

        if job.kind == "utterance" and speaker.first_audio_at is not None:
            latency = int((speaker.first_audio_at - job.received_at) * 1000)
            await self.session.log_event("turn_latency", ms=latency, tts=self.tts_used)
        if outcome is not None and job.kind == "utterance":
            await self._send_quiet({
                "type": "lead_update", "lead": outcome.lead, "qualification": outcome.qualification,
                "field_changes": outcome.field_changes, "pending_clarifications": outcome.pending_clarifications,
                "intent": outcome.intent, "language": outcome.language, "next_action": outcome.next_action,
            })

        if self.pending_barge is not None:
            heard, self.pending_barge = self.pending_barge, None
            await self.session.handle_barge_in(heard)
        elif not speaker.cancelled:
            await speaker.wait_played()
        if self.speaker is speaker:
            self.set_state("listening")
        self.touch()

    async def _silence_watchdog(self) -> None:
        timeout = self.settings.silence_timeout_s
        while not self.closed.is_set() and not self.session.ended:
            await asyncio.sleep(min(0.25, timeout / 4))
            idle = time.monotonic() - self.last_activity
            if self.state == "listening" and not self.caller_speaking and self.jobs.empty() and idle >= timeout:
                self.touch()
                self.jobs.put_nowait(Job("silence"))

    # --- input from the transport ---------------------------------------------------------------

    async def on_caller_audio(self, pcm: bytes) -> None:
        if self.closed.is_set():
            return
        if self.recorder:
            self.recorder.add_caller(pcm)
        await self.stt.send_audio(pcm)
        ev = self.vad.process(pcm)
        if ev is None:
            return
        if ev.type == "speech_start":
            await self.on_speech_start("server_vad")
        else:
            self.caller_speaking = False
            self.touch()

    async def on_client_message(self, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "speech_started":
            await self.on_speech_start("client_vad")
        elif kind == "speech_ended":
            self.caller_speaking = False
            self.touch()
        elif kind == "barge_in":
            await self.barge_in("client", mark=msg.get("mark"), played_ms=msg.get("played_ms"), played_chars=msg.get("played_chars"))
        elif kind == "playback_mark":
            if self.speaker and isinstance(msg.get("mark"), int):
                self.speaker.ack(msg["mark"])
        elif kind == "transcript_interim":
            await self.on_stt(STTEvent("interim", text=str(msg.get("text", ""))))
        elif kind in ("transcript_final", "text_input"):
            await self.on_stt(STTEvent(
                "final", text=str(msg.get("text", ""))[: self.settings.public_max_text_chars],
                confidence=msg.get("confidence") if kind == "transcript_final" else 1.0,
                language=msg.get("language") if msg.get("language") in ("en", "hi", "hinglish") else None,
            ))
        elif kind == "hangup":
            await self.hangup()

    async def on_stt(self, ev: STTEvent) -> None:
        if ev.type == "speech_started":
            await self.on_speech_start("stt")
        elif ev.type == "interim":
            self.touch()
            self.caller_speaking = True
            await self._send_quiet({"type": "transcript_interim", "text": ev.text})
            # Two or more words while the agent talks is a real interruption, not a cough.
            if self.state == "speaking" and len(ev.text.split()) >= 2:
                await self.barge_in("stt_interim")
        elif ev.type == "final":
            self.caller_speaking = False
            self.touch()
            self.jobs.put_nowait(Job("utterance", text=ev.text, confidence=ev.confidence, language=ev.language,
                                     start_ms=ev.start_ms, end_ms=ev.end_ms))
        elif ev.type == "error":
            await self.session.log_event("stt_reconnect" if not ev.fatal else "stt_error", error=ev.text[:300])
            if ev.fatal and not self.session.ended:
                await self._end_call(failure_reason="STT_ERROR")

    async def on_speech_start(self, source: str) -> None:
        self.caller_speaking = True
        self.touch()
        if self.state == "speaking":
            await self.barge_in(source)

    async def barge_in(self, source: str, mark: int | None = None, played_ms: int | None = None, played_chars: int | None = None) -> None:
        sp = self.speaker
        if sp is None or sp.cancelled or self.state != "speaking":
            return
        heard = sp.heard_text(mark, played_ms, played_chars)
        sp.cancel()
        await self.transport.clear()
        if self.recorder:
            self.recorder.cut_agent()
        self.set_state("listening")
        self.touch()
        self.bus.publish({"type": "barge_in", "call_id": self.session.call_id, "source": source, "heard": heard})
        if sp.turn_running:
            self.pending_barge = heard  # applied once the turn has been saved
        else:
            await self.session.handle_barge_in(heard)

    # --- ending -------------------------------------------------------------------------------------

    async def hangup(self) -> None:
        """The caller hung up normally."""
        if not self.session.ended:
            await self.session.end()
        await self._after_end()

    async def _end_call(self, failure_reason: str | None) -> None:
        if not self.session.ended:
            await self.session.end(failure_reason=failure_reason)
        await self._after_end()

    async def _after_end(self) -> None:
        if self.closed.is_set():
            return
        call = await self._call_row()
        await self._send_quiet({
            "type": "call_ended", "status": call.status if call else None, "outcome": call.outcome if call else None,
            "failure_reason": call.failure_reason if call else None,
        })
        self.closed.set()

    async def _call_row(self) -> Call | None:
        async with session_factory()() as db:
            return await db.get(Call, self.session.call_id)

    async def shutdown(self) -> None:
        """Transport gone. Ends the call as DROPPED if it was still live, saves the recording."""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        if not self.session.ended:
            await self.session.end(failure_reason="DROPPED")
        self.closed.set()
        if self.speaker:
            self.speaker.cancel()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        with contextlib.suppress(Exception):
            await self.stt.close()
        await self._save_recording()
        if self.session.post_call_task:
            with contextlib.suppress(Exception):
                await self.session.post_call_task
        if self._on_ended:
            await self._on_ended()

    async def _save_recording(self) -> None:
        if not self.recorder:
            return
        rel = Path("recordings") / f"{self.session.call_id}.wav"
        path = Path(self.settings.storage_dir) / rel
        saved = await asyncio.to_thread(self.recorder.save, path)
        if saved is None:
            return
        async with session_factory()() as db:
            call = await db.get(Call, self.session.call_id)
            if call is not None:
                call.recording_path = rel.as_posix()
                await db.commit()
