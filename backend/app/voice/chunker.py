"""Splits the streaming LLM reply into speakable segments for TTS.

TTS starts on the first complete sentence instead of waiting for the whole reply. Very long
sentences are cut at a comma so the first audio isn't delayed.
"""

from __future__ import annotations

import re

_SENTENCE_END = re.compile(r"([.!?।]+[\"')\]]?)(\s+|$)")
_SOFT_BREAK = re.compile(r"([,;:—–])\s+")
_ABBREV = {"mr", "mrs", "ms", "dr", "rs", "st", "no", "vs", "approx", "sq", "ft", "sr", "jr", "e.g", "i.e"}


def _is_abbreviation(buf: str, m: re.Match[str]) -> bool:
    if m.group(1) != ".":
        return False
    word = re.search(r"([\w.]+)$", buf[: m.start(1)])
    return bool(word) and word.group(1).lower() in _ABBREV


class SentenceChunker:
    def __init__(self, max_chars: int = 140, min_chars: int = 12) -> None:
        self.buf = ""
        self.max_chars = max_chars
        self.min_chars = min_chars

    def feed(self, text: str) -> list[str]:
        self.buf += text
        out: list[str] = []
        while True:
            m = _SENTENCE_END.search(self.buf)
            # Avoid splitting "Rs. 50" or "Mr. Sharma" style abbreviations into tiny pieces.
            while m and m.end() < len(self.buf) and (m.end(1) < self.min_chars or _is_abbreviation(self.buf, m)):
                m = _SENTENCE_END.search(self.buf, m.end())
            if m and m.end() == len(self.buf) and _is_abbreviation(self.buf, m):
                m = None  # "... Rs." at the end of the buffer: wait for more text
            if m and m.group(2):  # sentence end followed by whitespace: complete
                out.append(self.buf[: m.end(1)].strip())
                self.buf = self.buf[m.end() :]
                continue
            if len(self.buf) > self.max_chars:
                soft = list(_SOFT_BREAK.finditer(self.buf, 0, self.max_chars))
                if soft:
                    cut = soft[-1].end(1)
                    out.append(self.buf[:cut].strip())
                    self.buf = self.buf[cut:].lstrip()
                    continue
            break
        return [s for s in out if s]

    def flush(self) -> list[str]:
        rest = self.buf.strip()
        self.buf = ""
        return [rest] if rest else []
