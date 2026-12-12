"""Text-to-speech adapters. Every provider yields PCM16 mono chunks at the internal rate.

TTSChain tries providers in order and falls back to the next one on error. For browser calls
the last resort is the browser's own speechSynthesis (the server sends text, not audio).
"""

from __future__ import annotations

import base64
import logging
import re
from collections.abc import AsyncIterator
from typing import Any, Protocol

import httpx

from app.config import Settings
from app.voice.audio import resample, tone, wav_to_pcm

log = logging.getLogger(__name__)

CHUNK_MS = 100  # audio is sent in small chunks so a barge-in can stop it quickly


class TTSError(Exception):
    pass


class TTSProvider(Protocol):
    name: str

    def synthesize(self, text: str, language: str) -> AsyncIterator[bytes]: ...


def _chunks(pcm: bytes, sample_rate: int) -> list[bytes]:
    size = int(sample_rate * CHUNK_MS / 1000) * 2
    return [pcm[i : i + size] for i in range(0, len(pcm), size)]


class SarvamTTS:
    name = "sarvam"
    MAX_CHARS = 2500

    def __init__(self, settings: Settings, sample_rate: int, client: httpx.AsyncClient | None = None) -> None:
        if not settings.sarvam_api_key:
            raise ValueError("SARVAM_API_KEY is not set")
        self.s = settings
        self.sample_rate = sample_rate
        self.client = client or httpx.AsyncClient(timeout=settings.tts_timeout_s)

    def _language_code(self, language: str, text: str) -> str:
        if language == "hi" or re.search(r"[ऀ-ॿ]", text):
            return "hi-IN"
        if language == "hinglish":
            return self.s.sarvam_hinglish_language_code
        return "en-IN"

    async def synthesize(self, text: str, language: str) -> AsyncIterator[bytes]:
        body = {
            "text": text[: self.MAX_CHARS],
            "language_code": self._language_code(language, text),
            "model": self.s.sarvam_model,
            "speaker": self.s.sarvam_speaker,
            "pace": self.s.sarvam_pace,
            "speech_sample_rate": self.sample_rate,
            "output_audio_codec": "wav",
        }
        try:
            r = await self.client.post(self.s.sarvam_url, json=body, headers={"api-subscription-key": self.s.sarvam_api_key or ""})
        except httpx.HTTPError as e:
            raise TTSError(f"sarvam request failed: {e}") from e
        if r.status_code != 200:
            raise TTSError(f"sarvam HTTP {r.status_code}: {r.text[:200]}")
        audios = r.json().get("audios") or []
        if not audios:
            raise TTSError("sarvam returned no audio")
        for b64 in audios:
            pcm = wav_to_pcm(base64.b64decode(b64), self.sample_rate)
            for chunk in _chunks(pcm, self.sample_rate):
                yield chunk


class ElevenLabsTTS:
    name = "elevenlabs"
    RATES = {16000, 22050, 24000, 44100}

    def __init__(self, settings: Settings, sample_rate: int, client: httpx.AsyncClient | None = None) -> None:
        if not settings.elevenlabs_api_key:
            raise ValueError("ELEVENLABS_API_KEY is not set")
        self.s = settings
        self.sample_rate = sample_rate
        self.source_rate = sample_rate if sample_rate in self.RATES else 16000
        self.client = client or httpx.AsyncClient(timeout=settings.tts_timeout_s)

    async def synthesize(self, text: str, language: str) -> AsyncIterator[bytes]:
        url = f"{self.s.elevenlabs_url}/{self.s.elevenlabs_voice_id}/stream"
        body: dict = {
            "text": text,
            "model_id": self.s.elevenlabs_model,
            # Lower stability = more expressive, human intonation; too low gets erratic.
            "voice_settings": {
                "stability": self.s.elevenlabs_stability,
                "similarity_boost": 0.8,
                "style": self.s.elevenlabs_style,
                "use_speaker_boost": True,
                "speed": self.s.elevenlabs_speed,
            },
        }
        if self.s.elevenlabs_model != "eleven_multilingual_v2":  # that model infers language itself
            # Hindi and Roman-script Hinglish are both pronounced as Hindi; English as Indian English.
            body["language_code"] = "en" if language == "en" else "hi"
        carry = b""
        size = int(self.source_rate * CHUNK_MS / 1000) * 2
        try:
            async with self.client.stream(
                "POST", url, params={"output_format": f"pcm_{self.source_rate}"}, json=body,
                headers={"xi-api-key": self.s.elevenlabs_api_key or ""},
            ) as r:
                if r.status_code != 200:
                    raise TTSError(f"elevenlabs HTTP {r.status_code}: {(await r.aread())[:200]!r}")
                async for data in r.aiter_bytes():
                    carry += data
                    while len(carry) >= size:
                        chunk, carry = carry[:size], carry[size:]
                        yield resample(chunk, self.source_rate, self.sample_rate)
        except httpx.HTTPError as e:
            raise TTSError(f"elevenlabs request failed: {e}") from e
        if len(carry) >= 2:
            yield resample(carry[: len(carry) - len(carry) % 2], self.source_rate, self.sample_rate)


class MockTTS:
    """A short tone whose length grows with the text. For tests and offline demos."""

    name = "mock"

    def __init__(self, sample_rate: int, ms_per_char: int = 5) -> None:
        self.sample_rate = sample_rate
        self.ms_per_char = ms_per_char

    async def synthesize(self, text: str, language: str) -> AsyncIterator[bytes]:
        ms = max(50, min(len(text) * self.ms_per_char, 8000))
        for chunk in _chunks(tone(ms, self.sample_rate, freq=330 if language == "hi" else 440), self.sample_rate):
            yield chunk


async def warm_up_elevenlabs(settings: Settings) -> None:
    """Speak one short word at startup so the voice is on the account and the connection is warm."""
    try:
        tts = ElevenLabsTTS(settings.model_copy(update={"tts_timeout_s": 30.0}), 16000)
        async for _ in tts.synthesize("Hello.", "en"):
            pass
        log.info("ElevenLabs voice %s ready", settings.elevenlabs_voice_id)
    except Exception as e:  # noqa: BLE001 - best effort; calls fall back to other voices
        log.warning("ElevenLabs warm-up failed: %s", e)


class TTSChain:
    def __init__(self, providers: list[TTSProvider], allow_client_tts: bool, budget: Any = None) -> None:
        self.providers = providers
        self.allow_client_tts = allow_client_tts
        self.failures: dict[str, int] = {}
        self.budget = budget  # app.security.TTSBudget: caps paid characters per day

    @property
    def name(self) -> str:
        names = [p.name for p in self.providers] + (["browser"] if self.allow_client_tts else [])
        return names[0] if names else "none"

    async def synthesize(self, text: str, language: str) -> AsyncIterator[tuple[str, bytes]]:
        """Yields (provider_name, pcm). Raises TTSError if every provider fails before
        producing audio; the caller then uses client TTS if allowed."""
        errors = []
        if self.budget is not None and self.providers and self.allow_client_tts:
            if not self.budget.available():
                raise TTSError("daily text-to-speech budget used up; using the browser voice")
            self.budget.spend(len(text))
        for p in self.providers:
            started = False
            try:
                async for chunk in p.synthesize(text, language):
                    started = True
                    yield p.name, chunk
                return
            except TTSError as e:
                self.failures[p.name] = self.failures.get(p.name, 0) + 1
                errors.append(f"{p.name}: {e}")
                log.warning("TTS provider %s failed: %s", p.name, e)
                if started:
                    return  # half a sentence was played; don't repeat it with another voice
        raise TTSError("; ".join(errors) or "no TTS provider configured")


def make_tts(settings: Settings, *, allow_client_tts: bool, sample_rate: int, budget: Any = None) -> TTSChain:
    providers: list[TTSProvider] = []
    want = settings.tts_provider
    if want == "mock":
        providers.append(MockTTS(sample_rate, settings.mock_tts_ms_per_char))
    elif want == "browser":
        pass
    else:
        order = ["sarvam", "elevenlabs"] if want in ("auto", "sarvam") else ["elevenlabs", "sarvam"]
        for name in order:
            if name == "sarvam" and settings.sarvam_api_key:
                providers.append(SarvamTTS(settings, sample_rate))
            elif name == "elevenlabs" and settings.elevenlabs_api_key:
                providers.append(ElevenLabsTTS(settings, sample_rate))
    if not providers and not allow_client_tts:
        raise ValueError("This channel needs server-side TTS: set SARVAM_API_KEY or ELEVENLABS_API_KEY")
    return TTSChain(providers, allow_client_tts, budget)
