"""The agent's brain: one streaming Claude request per customer turn.

The reply streams first (for low time-to-first-audio) and the rest of the structured turn
record (intent, extracted fields, next action) follows in the same JSON object, guaranteed
by structured outputs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic
from pydantic import BaseModel, Field, ValidationError

from app.agent import prompts
from app.config import Settings

log = logging.getLogger(__name__)

ReplyCallback = Callable[[str], Awaitable[None]]


# --- Data passed in and out of the brain ------------------------------------------------------


class FieldUpdate(BaseModel):
    field: str
    value: str = ""
    change_type: str = "initial"
    budget_min_inr: int = 0
    budget_max_inr: int = 0
    callback_time_iso: str = ""
    timeline_months: int = 0


class TurnOutput(BaseModel):
    reply: str
    reply_romanized: str = ""
    language: str = "en"
    intent: str = "provide_info"
    field_updates: list[FieldUpdate] = Field(default_factory=list)
    off_topic: bool = False
    sentiment: str = "neutral"
    stage: str = "discovery"
    next_action: str = "continue"


class SummaryOutput(BaseModel):
    summary: str
    next_action: str = "none"
    sentiment: str = "neutral"
    key_facts: list[str] = Field(default_factory=list)


@dataclass
class TurnContext:
    call_id: str
    customer_text: str
    reply_language: str
    call_state: dict[str, Any]  # rendered into <call_state>
    history: list[dict[str, str]]  # [{"role": "user"|"assistant", "content": str}], oldest first
    # Plain copies of a few state items the mock brain uses directly.
    record: dict[str, Any] = field(default_factory=dict)
    pending: list[dict[str, Any]] = field(default_factory=list)
    ask_next: list[str] = field(default_factory=list)


@dataclass
class TurnResult:
    output: TurnOutput
    latency_ms: int  # request start -> full JSON
    first_token_ms: int | None  # request start -> first reply text
    model: str
    refused: bool = False


class BrainError(Exception):
    def __init__(self, message: str, partial_reply: str = "") -> None:
        super().__init__(message)
        self.partial_reply = partial_reply


class BrainTimeout(BrainError):
    pass


class Brain(Protocol):
    name: str

    async def respond(
        self, ctx: TurnContext, on_reply: ReplyCallback | None = None, *, fallback: bool = False
    ) -> TurnResult: ...

    async def summarize(self, transcript: str, record: dict[str, Any]) -> SummaryOutput: ...

    async def compress(self, transcript: str) -> str: ...


# --- Incremental extraction of the "reply" string from streamed JSON ---------------------------


class ReplyStreamExtractor:
    """Feed raw JSON text chunks; get back newly decoded characters of the top-level
    "reply" string as soon as they arrive."""

    _ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}

    def __init__(self, key: str = "reply") -> None:
        self._needle = f'"{key}"'
        self._buf = ""
        self._pos = 0
        self._state = "seek"  # seek -> colon -> open -> in -> done
        self.text = ""

    @property
    def done(self) -> bool:
        return self._state == "done"

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out: list[str] = []
        buf = self._buf
        while self._pos < len(buf) and self._state != "done":
            if self._state == "seek":
                idx = buf.find(self._needle, self._pos)
                if idx < 0:
                    self._pos = max(self._pos, len(buf) - len(self._needle))
                    break
                self._pos = idx + len(self._needle)
                self._state = "colon"
            elif self._state in ("colon", "open"):
                ch = buf[self._pos]
                self._pos += 1
                if ch.isspace():
                    continue
                if self._state == "colon" and ch == ":":
                    self._state = "open"
                elif self._state == "open" and ch == '"':
                    self._state = "in"
                else:  # "reply" appeared somewhere that isn't the key; keep looking
                    self._state = "seek"
            else:  # in
                ch = buf[self._pos]
                if ch == '"':
                    self._pos += 1
                    self._state = "done"
                elif ch == "\\":
                    if self._pos + 1 >= len(buf):
                        break  # wait for the rest of the escape
                    nxt = buf[self._pos + 1]
                    if nxt == "u":
                        if self._pos + 6 > len(buf):
                            break
                        out.append(chr(int(buf[self._pos + 2 : self._pos + 6], 16)))
                        self._pos += 6
                    else:
                        out.append(self._ESCAPES.get(nxt, nxt))
                        self._pos += 2
                else:
                    out.append(ch)
                    self._pos += 1
        new = "".join(out)
        self.text += new
        return new


# --- Claude ---------------------------------------------------------------------------------------


REFUSAL_REPLIES = {
    "en": "Sorry, I can't help with that. Shall we get back to finding you the right home?",
    "hi": "माफ़ कीजिए, इसमें मैं मदद नहीं कर सकती। क्या हम आपके घर की बात आगे बढ़ाएं?",
    "hinglish": "Sorry, isme main help nahi kar sakti. Kya hum aapke ghar ki baat aage badhayein?",
}


def build_messages(ctx: TurnContext) -> list[dict[str, str]]:
    """History as alternating plain-text turns; the latest user turn carries the call state."""
    msgs: list[dict[str, str]] = [{"role": "user", "content": "(The call has connected.)"}]
    for m in ctx.history:
        if msgs and msgs[-1]["role"] == m["role"]:
            msgs[-1] = {"role": m["role"], "content": msgs[-1]["content"] + "\n" + m["content"]}
        else:
            msgs.append({"role": m["role"], "content": m["content"]})
    latest = (
        prompts.render_call_state(ctx.call_state)
        + f'\n<customer_said language="{ctx.call_state.get("detected_language", "")}">'
        + ctx.customer_text
        + "</customer_said>"
    )
    if msgs[-1]["role"] == "user":
        msgs[-1] = {"role": "user", "content": msgs[-1]["content"] + "\n" + latest}
    else:
        msgs.append({"role": "user", "content": latest})
    return msgs


class ClaudeBrain:
    name = "claude"

    def __init__(self, settings: Settings, client: anthropic.AsyncAnthropic | None = None) -> None:
        self.settings = settings
        self.client = client or (
            anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
            if settings.anthropic_api_key
            else anthropic.AsyncAnthropic()  # ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / ant profile
        )
        # Static, so it is cached across every turn of every call.
        self._system = [
            {
                "type": "text",
                "text": prompts.system_prompt(settings),
                "cache_control": {"type": "ephemeral"},
            }
        ]

    # Request shape ------------------------------------------------------------------------------

    def _thinking(self, model: str) -> dict[str, Any] | None:
        if self.settings.llm_thinking == "between_tools" and model.startswith("claude-sonnet-5-5"):
            return {"type": "between_tools"}  # no extended thinking: lowest latency
        return None  # omit: current models default to adaptive thinking

    def _stream(self, **kwargs: Any):
        if self.settings.llm_server_fallback and kwargs["model"].startswith(
            ("claude-sonnet-5-5", "claude-opus-5", "claude-fable-5")
        ):
            # Server-side refusal fallback: a declined request is retried on a fallback model
            # inside the same call instead of leaving the caller in silence.
            return self.client.beta.messages.stream(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
            )
        return self.client.messages.stream(**kwargs)

    build_messages = staticmethod(build_messages)

    # Turn -----------------------------------------------------------------------------------------

    async def respond(
        self, ctx: TurnContext, on_reply: ReplyCallback | None = None, *, fallback: bool = False
    ) -> TurnResult:
        model = self.settings.llm_summary_model if fallback else self.settings.llm_model
        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": 4096,
            "system": self._system,
            "messages": self.build_messages(ctx),
            "output_config": {
                "effort": self.settings.llm_effort,
                "format": {"type": "json_schema", "schema": prompts.TURN_SCHEMA},
            },
        }
        thinking = self._thinking(model)
        if thinking:
            kwargs["thinking"] = thinking

        extractor = ReplyStreamExtractor()
        loop = asyncio.get_running_loop()
        start = time.monotonic()
        first_token_ms: int | None = None
        try:
            async with asyncio.timeout(self.settings.llm_first_token_timeout_s) as deadline:
                async with self._stream(**kwargs) as stream:
                    async for chunk in stream.text_stream:
                        delta = extractor.feed(chunk)
                        if delta:
                            if first_token_ms is None:
                                first_token_ms = int((time.monotonic() - start) * 1000)
                                deadline.reschedule(loop.time() + self.settings.llm_total_timeout_s)
                            if on_reply:
                                await on_reply(delta)
                    message = await stream.get_final_message()
        except TimeoutError as e:
            raise BrainTimeout("LLM timed out", extractor.text) from e
        except anthropic.APIStatusError as e:
            raise BrainError(f"LLM API error {e.status_code}: {e.message}", extractor.text) from e
        except anthropic.APIConnectionError as e:
            raise BrainError("LLM connection error", extractor.text) from e

        latency_ms = int((time.monotonic() - start) * 1000)
        if message.stop_reason == "refusal":
            lang = ctx.reply_language if ctx.reply_language in REFUSAL_REPLIES else "en"
            out = TurnOutput(reply=REFUSAL_REPLIES[lang], language=lang, intent="unclear", next_action="continue")
            if on_reply and not extractor.text:
                await on_reply(out.reply)
            return TurnResult(out, latency_ms, first_token_ms, model, refused=True)
        if message.stop_reason == "max_tokens":
            raise BrainError("LLM output truncated", extractor.text)

        raw = "".join(b.text for b in message.content if b.type == "text")
        try:
            out = TurnOutput.model_validate(json.loads(raw))
        except (json.JSONDecodeError, ValidationError) as e:
            raise BrainError(f"invalid turn JSON: {e}", extractor.text) from e
        if on_reply and not extractor.done and out.reply and not extractor.text:
            await on_reply(out.reply)  # reply wasn't streamable for some reason; send it whole
        return TurnResult(out, latency_ms, first_token_ms, getattr(message, "model", model))

    # Post-call -------------------------------------------------------------------------------------

    async def summarize(self, transcript: str, record: dict[str, Any]) -> SummaryOutput:
        content = (
            "<customer_record>\n"
            + json.dumps(record, ensure_ascii=False, default=str)
            + "\n</customer_record>\n<transcript>\n"
            + transcript
            + "\n</transcript>"
        )
        response = await self.client.messages.create(
            model=self.settings.llm_summary_model,
            max_tokens=4000,
            system=prompts.SUMMARY_SYSTEM,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": prompts.SUMMARY_SCHEMA}},
        )
        if response.stop_reason == "refusal":
            return SummaryOutput(summary="Summary unavailable.")
        raw = "".join(b.text for b in response.content if b.type == "text")
        return SummaryOutput.model_validate(json.loads(raw))

    async def compress(self, transcript: str) -> str:
        response = await self.client.messages.create(
            model=self.settings.llm_summary_model,
            max_tokens=2000,
            system=prompts.COMPRESS_SYSTEM,
            messages=[{"role": "user", "content": transcript}],
            output_config={"effort": "low"},
        )
        return "".join(b.text for b in response.content if b.type == "text").strip()


class FallbackBrain:
    """Runs a primary Brain and falls back to a backup Brain on failure."""

    def __init__(self, primary: Brain, backup: Brain) -> None:
        self.primary = primary
        self.backup = backup
        self.name = primary.name

    async def respond(
        self, ctx: TurnContext, on_reply: ReplyCallback | None = None, *, fallback: bool = False
    ) -> TurnResult:
        try:
            return await self.primary.respond(ctx, on_reply, fallback=fallback)
        except BrainError as err:
            if err.partial_reply or not fallback:
                raise
            log.warning(
                "Primary brain (%s) failed on final retry (%s); falling back to %s.",
                self.primary.name,
                err,
                self.backup.name,
            )
            return await self.backup.respond(ctx, on_reply, fallback=False)

    async def summarize(self, transcript: str, record: dict[str, Any]) -> SummaryOutput:
        try:
            return await self.primary.summarize(transcript, record)
        except Exception as err:  # noqa: BLE001 - fall back to backup brain on any primary outage
            log.warning("Primary brain summarize failed (%s); using %s.", err, self.backup.name)
            return await self.backup.summarize(transcript, record)

    async def compress(self, transcript: str) -> str:
        try:
            return await self.primary.compress(transcript)
        except Exception as err:  # noqa: BLE001 - fall back to backup brain on any primary outage
            log.warning("Primary brain compress failed (%s); using %s.", err, self.backup.name)
            return await self.backup.compress(transcript)


def make_brain(settings: Settings) -> Brain:
    from app.agent.ollama_brain import OllamaBrain, ollama_available

    if settings.brain_mode == "mock":
        from app.agent.mock_brain import MockBrain

        log.warning("BRAIN_MODE=mock: using the offline rule-based brain.")
        return MockBrain(settings)

    if settings.brain_mode == "ollama":
        log.info("Using Ollama brain (%s at %s).", settings.ollama_model, settings.ollama_base_url)
        return OllamaBrain(settings)

    if settings.use_claude:
        claude = ClaudeBrain(settings)
        if settings.brain_mode == "auto" and ollama_available(settings.ollama_base_url, settings.ollama_model):
            log.info("Claude brain active with Ollama (%s) configured as backup.", settings.ollama_model)
            return FallbackBrain(claude, OllamaBrain(settings))
        return claude

    if ollama_available(settings.ollama_base_url, settings.ollama_model):
        log.info("No Anthropic credentials found: using Ollama backup brain (%s).", settings.ollama_model)
        return OllamaBrain(settings)

    from app.agent.mock_brain import MockBrain

    log.warning("No Anthropic credentials or reachable Ollama model found: using the offline rule-based brain.")
    return MockBrain(settings)
