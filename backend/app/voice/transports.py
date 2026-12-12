"""Transports: how agent audio reaches the caller.

Browser protocol (/ws/call/{id}), server -> client:
  JSON  ready | state | agent_text | speak (browser TTS) | audio_end | clear_audio |
        transcript_interim | transcript_final | lead_update | call_ended | error
  binary  4-byte little-endian mark id + PCM16 mono audio at `sample_rate`
The client answers `audio_end`/`speak` with {"type": "playback_mark", "mark": n} once that
segment has finished playing.

Twilio media streams (/ws/twilio): audio is 8 kHz mu-law, base64 in JSON "media" events;
"mark" events tell us when audio has been played; "clear" flushes Twilio's buffer.
"""

from __future__ import annotations

import asyncio
import base64
import struct
from typing import Any

from fastapi import WebSocket

from app.voice.audio import pcm_to_ulaw, resample


class BrowserTransport:
    supports_client_tts = True

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self._lock = asyncio.Lock()
        self.closed = False

    async def send_json(self, msg: dict[str, Any]) -> None:
        if self.closed:
            return
        async with self._lock:
            await self.ws.send_json(msg)

    async def send_audio(self, mark: int, pcm: bytes) -> None:
        if self.closed:
            return
        async with self._lock:
            await self.ws.send_bytes(struct.pack("<I", mark) + pcm)

    async def end_segment(self, mark: int, duration_ms: int) -> None:
        await self.send_json({"type": "audio_end", "mark": mark, "duration_ms": duration_ms})

    async def clear(self) -> None:
        await self.send_json({"type": "clear_audio"})


class TwilioTransport:
    supports_client_tts = False
    TWILIO_RATE = 8000

    def __init__(self, ws: WebSocket, sample_rate: int) -> None:
        self.ws = ws
        self.sample_rate = sample_rate
        self.stream_sid: str | None = None
        self._lock = asyncio.Lock()
        self.closed = False

    async def _send(self, msg: dict[str, Any]) -> None:
        if self.closed or not self.stream_sid:
            return
        async with self._lock:
            await self.ws.send_json(msg)

    async def send_json(self, msg: dict[str, Any]) -> None:
        return None  # a phone has no screen; dashboard updates go through /ws/live

    async def send_audio(self, mark: int, pcm: bytes) -> None:
        ulaw = pcm_to_ulaw(resample(pcm, self.sample_rate, self.TWILIO_RATE))
        await self._send({"event": "media", "streamSid": self.stream_sid,
                          "media": {"payload": base64.b64encode(ulaw).decode()}})

    async def end_segment(self, mark: int, duration_ms: int) -> None:
        await self._send({"event": "mark", "streamSid": self.stream_sid, "mark": {"name": str(mark)}})

    async def clear(self) -> None:
        await self._send({"event": "clear", "streamSid": self.stream_sid})
