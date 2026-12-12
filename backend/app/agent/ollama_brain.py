"""Local Ollama brain with the same interface and JSON schema as ClaudeBrain."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import httpx
from pydantic import ValidationError

from app.agent import prompts
from app.agent.brain import (
    BrainError,
    BrainTimeout,
    ReplyCallback,
    ReplyStreamExtractor,
    SummaryOutput,
    TurnContext,
    TurnOutput,
    TurnResult,
    build_messages,
)
from app.config import Settings

log = logging.getLogger(__name__)


def _matches_model(installed: str, configured: str) -> bool:
    if installed == configured:
        return True
    if ":" not in configured and installed == f"{configured}:latest":
        return True
    return False


async def warm_up_ollama(settings: Settings) -> None:
    """Pre-load the Ollama model into memory at startup so the first call turn is fast."""
    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(url, json={"model": settings.ollama_model, "keep_alive": "10m"})
            resp.raise_for_status()
        log.info("Ollama model %s warmed up.", settings.ollama_model)
    except Exception as exc:  # noqa: BLE001 - best-effort startup warmup
        log.debug("Ollama warmup skipped/failed: %s", exc)


def ollama_available(base_url: str, model: str) -> bool:
    """Quick synchronous check for a running Ollama server with `model` pulled."""
    url = base_url.rstrip("/")
    try:
        resp = httpx.get(f"{url}/api/tags", timeout=1.5)
        resp.raise_for_status()
        models = [m.get("name", "") for m in resp.json().get("models", [])]
    except (httpx.HTTPError, ValueError):
        return False

    if any(_matches_model(name, model) for name in models):
        return True
    log.warning(
        "Ollama is reachable at %s, but model %r is not pulled (installed: %s). Run: ollama pull %s",
        url,
        model,
        ", ".join(models) or "none",
        model,
    )
    return False


_OLLAMA_REMINDER = (
    "\n\n# JSON extraction reminder\n"
    "- Emit a separate `field_updates` entry for EVERY detail in `<customer_said>` (name, requirement, location, budget, timeline, preferred_callback_time).\n"
    "- Only set `next_action` to `schedule_callback` AFTER a specific future callback time is agreed and recorded in `field_updates`."
)


class OllamaBrain:
    """Runs turns, post-call summaries and compression against a local Ollama server."""

    name = "ollama"

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._client = client
        self._base_url = settings.ollama_base_url.rstrip("/")
        self._system = prompts.system_prompt(settings) + _OLLAMA_REMINDER

    def _get_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.AsyncClient(timeout=None), True

    async def respond(
        self, ctx: TurnContext, on_reply: ReplyCallback | None = None, *, fallback: bool = False
    ) -> TurnResult:
        model = self.settings.ollama_model
        messages = [{"role": "system", "content": self._system}, *build_messages(ctx)]
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "format": prompts.TURN_SCHEMA,
            "keep_alive": "10m",
            "options": {"temperature": 0.2},
        }

        extractor = ReplyStreamExtractor()
        raw_parts: list[str] = []
        loop = asyncio.get_running_loop()
        start = time.monotonic()
        first_token_ms: int | None = None
        saw_any_token = False

        client, should_close = self._get_client()
        try:
            async with asyncio.timeout(self.settings.ollama_first_token_timeout_s) as deadline:
                async with client.stream("POST", f"{self._base_url}/api/chat", json=payload) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        chunk = json.loads(line)
                        if chunk.get("error"):
                            raise BrainError(f"Ollama error: {chunk['error']}", extractor.text)
                        content = (chunk.get("message") or {}).get("content") or ""
                        if content:
                            if not saw_any_token:
                                saw_any_token = True
                                deadline.reschedule(loop.time() + self.settings.ollama_total_timeout_s)
                            raw_parts.append(content)
                            delta = extractor.feed(content)
                            if delta:
                                if first_token_ms is None:
                                    first_token_ms = int((time.monotonic() - start) * 1000)
                                if on_reply:
                                    await on_reply(delta)
                        if chunk.get("done"):
                            break
        except TimeoutError as e:
            raise BrainTimeout("Ollama timed out", extractor.text) from e
        except httpx.HTTPStatusError as e:
            raise BrainError(f"Ollama HTTP error {e.response.status_code}", extractor.text) from e
        except httpx.HTTPError as e:
            raise BrainError(f"Ollama connection error: {e}", extractor.text) from e
        except json.JSONDecodeError as e:
            raise BrainError(f"Invalid Ollama stream chunk: {e}", extractor.text) from e
        finally:
            if should_close:
                await client.aclose()

        latency_ms = int((time.monotonic() - start) * 1000)
        raw = "".join(raw_parts).strip()
        try:
            out = TurnOutput.model_validate(json.loads(raw))
        except (json.JSONDecodeError, ValidationError) as e:
            raise BrainError(f"Invalid Ollama turn JSON: {e}", extractor.text) from e

        has_callback = bool(ctx.record.get("preferred_callback_time")) or any(
            u.field == "preferred_callback_time" and u.callback_time_iso for u in out.field_updates
        )
        if out.next_action == "schedule_callback" and not has_callback:
            out.next_action = "continue"

        if on_reply and not extractor.done and out.reply and not extractor.text:
            await on_reply(out.reply)
        if first_token_ms is None:
            first_token_ms = latency_ms
        return TurnResult(out, latency_ms, first_token_ms, model)

    async def summarize(self, transcript: str, record: dict[str, Any]) -> SummaryOutput:
        content = (
            "<customer_record>\n"
            + json.dumps(record, ensure_ascii=False, default=str)
            + "\n</customer_record>\n<transcript>\n"
            + transcript
            + "\n</transcript>"
        )
        payload = {
            "model": self.settings.ollama_model,
            "messages": [
                {"role": "system", "content": prompts.SUMMARY_SYSTEM},
                {"role": "user", "content": content},
            ],
            "stream": False,
            "format": prompts.SUMMARY_SCHEMA,
            "keep_alive": "10m",
            "options": {"temperature": 0.2},
        }
        client, should_close = self._get_client()
        try:
            resp = await client.post(
                f"{self._base_url}/api/chat",
                json=payload,
                timeout=self.settings.ollama_total_timeout_s,
            )
            resp.raise_for_status()
            raw = (resp.json().get("message") or {}).get("content") or "{}"
            return SummaryOutput.model_validate(json.loads(raw))
        finally:
            if should_close:
                await client.aclose()

    async def compress(self, transcript: str) -> str:
        payload = {
            "model": self.settings.ollama_model,
            "messages": [
                {"role": "system", "content": prompts.COMPRESS_SYSTEM},
                {"role": "user", "content": transcript},
            ],
            "stream": False,
            "keep_alive": "10m",
            "options": {"temperature": 0.2},
        }
        client, should_close = self._get_client()
        try:
            resp = await client.post(
                f"{self._base_url}/api/chat",
                json=payload,
                timeout=self.settings.ollama_total_timeout_s,
            )
            resp.raise_for_status()
            return ((resp.json().get("message") or {}).get("content") or "").strip()
        finally:
            if should_close:
                await client.aclose()
