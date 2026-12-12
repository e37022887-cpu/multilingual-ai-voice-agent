"""Two-track call recorder: caller on the left channel, agent on the right.

Caller audio arrives as a continuous stream, so its position is the call clock. When there is no
caller audio at all (typed replies with the microphone off), elapsed wall-clock time is the clock. Agent audio is
placed at the clock position where it was sent (it can't start before the end of the previous
agent segment), and is cut at the barge-in point when the caller interrupts.
"""

from __future__ import annotations

import time
from pathlib import Path

from app.voice.audio import write_stereo_wav


class CallRecorder:
    def __init__(self, sample_rate: int) -> None:
        self.sample_rate = sample_rate
        self.caller = bytearray()
        self.agent = bytearray()
        self._agent_cursor = 0  # byte offset where the next agent audio goes
        self._t0 = time.monotonic()

    @property
    def clock_bytes(self) -> int:
        if self.caller:
            return len(self.caller)
        return int((time.monotonic() - self._t0) * self.sample_rate) * 2

    def add_caller(self, pcm: bytes) -> None:
        self.caller.extend(pcm)

    def add_agent(self, pcm: bytes) -> None:
        start = max(self._agent_cursor, self.clock_bytes)
        start -= start % 2
        if len(self.agent) < start:
            self.agent.extend(bytes(start - len(self.agent)))
        end = start + len(pcm)
        self.agent[start:end] = pcm
        self._agent_cursor = end

    def cut_agent(self) -> None:
        """Barge-in: whatever was queued after 'now' was never heard."""
        now = self.clock_bytes - self.clock_bytes % 2
        if len(self.agent) > now:
            del self.agent[now:]
        self._agent_cursor = now

    def save(self, path: Path) -> Path | None:
        if not self.caller and not self.agent:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        write_stereo_wav(str(path), bytes(self.caller), bytes(self.agent), self.sample_rate)
        return path
