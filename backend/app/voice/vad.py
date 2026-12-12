"""Energy-based voice activity detection (server side).

The browser runs its own VAD for instant barge-in; this one is used for Twilio calls (no client
VAD there), as a backup for the browser, and to keep the silence timer from firing while the
caller is talking.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.voice.audio import rms


@dataclass
class VADEvent:
    type: str  # speech_start | speech_end
    at_ms: int


class EnergyVAD:
    def __init__(self, sample_rate: int, threshold: float = 500.0, min_speech_ms: int = 150, hangover_ms: int = 400) -> None:
        self.sample_rate = sample_rate
        self.base_threshold = threshold
        self.threshold = threshold
        self.min_speech_ms = min_speech_ms
        self.hangover_ms = hangover_ms
        self.speaking = False
        self._voiced_ms = 0
        self._quiet_ms = 0
        self._clock_ms = 0

    def set_echo_guard(self, agent_speaking: bool) -> None:
        """While the agent talks, require louder speech so its own voice (echo) isn't a barge-in."""
        self.threshold = self.base_threshold * (2.0 if agent_speaking else 1.0)

    def process(self, pcm: bytes) -> VADEvent | None:
        frame_ms = int(len(pcm) / 2 * 1000 / self.sample_rate)
        self._clock_ms += frame_ms
        loud = rms(pcm) >= self.threshold
        if not self.speaking:
            self._voiced_ms = self._voiced_ms + frame_ms if loud else 0
            if self._voiced_ms >= self.min_speech_ms:
                self.speaking = True
                self._quiet_ms = 0
                return VADEvent("speech_start", self._clock_ms - self._voiced_ms)
        else:
            self._quiet_ms = 0 if loud else self._quiet_ms + frame_ms
            if self._quiet_ms >= self.hangover_ms:
                self.speaking = False
                self._voiced_ms = 0
                return VADEvent("speech_end", self._clock_ms - self._quiet_ms)
        return None
