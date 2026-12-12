"""Speech-to-text adapters.

- DeepgramSTT: streams caller audio to Deepgram (nova-3, language=multi for English/Hindi
  code-switching) over a raw websocket and turns its messages into STTEvents.
- ClientSTT: the browser does recognition itself (Web Speech API) and sends text; the server
  only records the audio. Free, and what the tests use.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlencode

import websockets
from websockets.asyncio.client import ClientConnection, connect

from app.agent.language import detect_language
from app.config import Settings

log = logging.getLogger(__name__)


@dataclass
class STTEvent:
    type: str  # speech_started | interim | final | error
    text: str = ""
    confidence: float | None = None
    language: str | None = None  # en | hi | hinglish
    start_ms: int | None = None
    end_ms: int | None = None
    fatal: bool = False


STTCallback = Callable[[STTEvent], Awaitable[None]]


class STTStream(Protocol):
    name: str

    async def start(self, on_event: STTCallback) -> None: ...

    async def send_audio(self, pcm: bytes) -> None: ...

    async def close(self) -> None: ...


class ClientSTT:
    """Recognition happens in the browser; transcripts arrive as client messages."""

    name = "browser"

    async def start(self, on_event: STTCallback) -> None:
        return None

    async def send_audio(self, pcm: bytes) -> None:
        return None

    async def close(self) -> None:
        return None


def map_languages(codes: list[str], text: str) -> str | None:
    """Deepgram BCP-47 codes (per word / per alternative) -> en | hi | hinglish."""
    hi = sum(1 for c in codes if c.lower().startswith("hi"))
    en = sum(1 for c in codes if c.lower().startswith("en"))
    if hi and en:
        return "hinglish"
    if hi:
        # Hindi words written in Latin script are Hinglish as far as the reply is concerned.
        return "hi" if detect_language(text) == "hi" else "hinglish"
    if en:
        return detect_language(text)  # romanized Hindi can come back tagged as English
    return None


class DeepgramSTT:
    name = "deepgram"
    RECONNECT_ATTEMPTS = 3
    BUFFER_SECONDS = 2.0

    def __init__(self, settings: Settings, sample_rate: int) -> None:
        if not settings.deepgram_api_key:
            raise ValueError("DEEPGRAM_API_KEY is not set")
        self.settings = settings
        self.sample_rate = sample_rate
        self._ws: ClientConnection | None = None
        self._on_event: STTCallback | None = None
        self._tasks: list[asyncio.Task] = []
        self._closing = False
        self._last_send = time.monotonic()
        # Recent audio, re-sent after a reconnect so the words being spoken aren't lost.
        self._ring: deque[bytes] = deque()
        self._ring_bytes = 0
        self._parts: list[str] = []
        self._confs: list[float] = []
        self._langs: list[str] = []
        self._start_s: float | None = None
        self._end_s: float | None = None
        self._lock = asyncio.Lock()

    @property
    def url(self) -> str:
        params = {
            "model": self.settings.deepgram_model,
            "language": self.settings.deepgram_language,
            "encoding": "linear16",
            "sample_rate": self.sample_rate,
            "channels": 1,
            "interim_results": "true",
            "endpointing": self.settings.deepgram_endpointing_ms,
            "utterance_end_ms": self.settings.deepgram_utterance_end_ms,
            "vad_events": "true",
            "smart_format": "true",
            "punctuate": "true",
        }
        return f"{self.settings.deepgram_url}?{urlencode(params)}"

    async def _connect(self) -> None:
        self._ws = await connect(
            self.url,
            additional_headers={"Authorization": f"Token {self.settings.deepgram_api_key}"},
            max_size=None,
            open_timeout=10,
        )

    async def start(self, on_event: STTCallback) -> None:
        self._on_event = on_event
        await self._connect()
        self._tasks = [asyncio.create_task(self._receive_loop()), asyncio.create_task(self._keepalive_loop())]

    async def send_audio(self, pcm: bytes) -> None:
        self._ring.append(pcm)
        self._ring_bytes += len(pcm)
        limit = int(self.BUFFER_SECONDS * self.sample_rate * 2)
        while self._ring_bytes > limit and self._ring:
            self._ring_bytes -= len(self._ring.popleft())
        ws = self._ws
        if ws is None:
            return
        try:
            await ws.send(pcm)
            self._last_send = time.monotonic()
        except websockets.ConnectionClosed:
            pass  # the receive loop handles reconnecting

    async def _keepalive_loop(self) -> None:
        while not self._closing:
            await asyncio.sleep(3)
            if self._ws is not None and time.monotonic() - self._last_send > 5:
                with contextlib.suppress(websockets.ConnectionClosed):
                    await self._ws.send(json.dumps({"type": "KeepAlive"}))

    async def _emit(self, ev: STTEvent) -> None:
        if self._on_event:
            try:
                await self._on_event(ev)
            except Exception:  # noqa: BLE001
                log.exception("STT event handler failed")

    async def _receive_loop(self) -> None:
        attempts = 0
        while not self._closing:
            ws = self._ws
            try:
                assert ws is not None
                async for raw in ws:
                    if isinstance(raw, bytes):
                        continue
                    await self._handle(json.loads(raw))
                    attempts = 0
                if self._closing:
                    return
                raise websockets.ConnectionClosedError(None, None)
            except (websockets.ConnectionClosed, OSError, AssertionError) as e:
                if self._closing:
                    return
                attempts += 1
                fatal = attempts > self.RECONNECT_ATTEMPTS
                await self._emit(STTEvent("error", text=f"deepgram connection lost: {e}", fatal=fatal))
                if fatal:
                    return
                await asyncio.sleep(0.5 * attempts)
                try:
                    await self._connect()
                    for chunk in list(self._ring):
                        await self._ws.send(chunk)  # type: ignore[union-attr]
                except (OSError, websockets.WebSocketException) as e2:
                    log.warning("deepgram reconnect failed: %s", e2)

    def _flush_utterance(self) -> STTEvent | None:
        text = " ".join(p for p in self._parts if p).strip()
        if not text:
            return None
        ev = STTEvent(
            "final",
            text=text,
            confidence=round(sum(self._confs) / len(self._confs), 3) if self._confs else None,
            language=map_languages(self._langs, text),
            start_ms=int(self._start_s * 1000) if self._start_s is not None else None,
            end_ms=int(self._end_s * 1000) if self._end_s is not None else None,
        )
        self._parts, self._confs, self._langs = [], [], []
        self._start_s = self._end_s = None
        return ev

    async def _handle(self, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "SpeechStarted":
            await self._emit(STTEvent("speech_started"))
        elif kind == "Results":
            alts = (msg.get("channel") or {}).get("alternatives") or [{}]
            alt = alts[0]
            transcript = (alt.get("transcript") or "").strip()
            if msg.get("is_final"):
                if transcript:
                    self._parts.append(transcript)
                    if alt.get("confidence") is not None:
                        self._confs.append(float(alt["confidence"]))
                    words = alt.get("words") or []
                    self._langs.extend(w["language"] for w in words if w.get("language"))
                    if not words:
                        self._langs.extend(alt.get("languages") or [])
                    if words:
                        self._start_s = words[0].get("start") if self._start_s is None else self._start_s
                        self._end_s = words[-1].get("end")
                if msg.get("speech_final"):
                    ev = self._flush_utterance()
                    if ev:
                        await self._emit(ev)
            elif transcript:
                partial = " ".join(self._parts + [transcript])
                await self._emit(STTEvent("interim", text=partial))
        elif kind == "UtteranceEnd":
            ev = self._flush_utterance()  # ignored if speech_final already flushed
            if ev:
                await self._emit(ev)
        elif kind == "Error":
            await self._emit(STTEvent("error", text=str(msg.get("description") or msg)))

    async def close(self) -> None:
        self._closing = True
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.send(json.dumps({"type": "CloseStream"}))
            with contextlib.suppress(Exception):
                await self._ws.close()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t


def make_stt(settings: Settings, *, client_can_recognize: bool, sample_rate: int) -> STTStream:
    """Pick the STT for a call. Twilio calls pass client_can_recognize=False."""
    want = settings.stt_provider
    if want == "auto":
        want = "deepgram" if settings.deepgram_api_key else "browser"
    if want == "deepgram":
        return DeepgramSTT(settings, sample_rate)
    if want == "mock":
        stt = ClientSTT()
        stt.name = "mock"
        return stt
    if not client_can_recognize:
        raise ValueError("This channel needs server-side STT: set DEEPGRAM_API_KEY")
    return ClientSTT()
