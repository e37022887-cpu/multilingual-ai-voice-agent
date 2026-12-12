"""Conversation memory.

Short-term: the turns of this call. The last `window` turns go to the LLM verbatim; older ones
are compressed into a rolling summary in the background so long calls stay fast.
Long-term: facts and summaries from earlier calls with the same customer (customer_memories).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from app.agent.brain import Brain

log = logging.getLogger(__name__)


@dataclass
class MemoryTurn:
    role: str  # user | assistant
    content: str


@dataclass
class ConversationMemory:
    window: int = 20
    turns: list[MemoryTurn] = field(default_factory=list)
    rolling_summary: str = ""
    _compressed_upto: int = 0
    _task: asyncio.Task | None = None

    def add(self, role: str, content: str) -> None:
        self.turns.append(MemoryTurn(role, content))

    def replace_last_assistant(self, content: str) -> None:
        """After a barge-in, keep only what the customer actually heard."""
        for t in reversed(self.turns):
            if t.role == "assistant":
                t.content = content
                return

    def history(self) -> list[dict[str, str]]:
        """Turns after the compressed part, capped at the window."""
        recent = self.turns[self._compressed_upto :][-self.window :]
        return [{"role": t.role, "content": t.content} for t in recent]

    def maybe_compress(self, brain: Brain) -> None:
        """Start a background compression when the uncompressed part grows past 1.5x window."""
        uncompressed = len(self.turns) - self._compressed_upto
        if uncompressed <= int(self.window * 1.5) or (self._task and not self._task.done()):
            return
        cut = len(self.turns) - self.window
        chunk = self.turns[self._compressed_upto : cut]
        text = "\n".join(f"{'Customer' if t.role == 'user' else 'Agent'}: {t.content}" for t in chunk)
        if self.rolling_summary:
            text = f"Summary so far: {self.rolling_summary}\n\n{text}"

        async def _run() -> None:
            try:
                self.rolling_summary = await brain.compress(text)
                self._compressed_upto = cut
            except Exception:  # noqa: BLE001 - compression is best-effort; the window still works
                log.exception("history compression failed")

        self._task = asyncio.create_task(_run())
