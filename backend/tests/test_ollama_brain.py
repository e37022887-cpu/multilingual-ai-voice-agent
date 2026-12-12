"""OllamaBrain and backup-brain routing tests using mocked HTTP transport."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest

from app.agent import prompts
from app.agent.brain import BrainError, BrainTimeout, FallbackBrain, TurnContext, make_brain
from app.agent.mock_brain import MockBrain
from app.agent.ollama_brain import OllamaBrain
from app.config import Settings

TURN = {
    "reply": "Sure, 3BHK then. What's your budget?",
    "reply_romanized": "",
    "language": "en",
    "intent": "change_requirement",
    "field_updates": [
        {
            "field": "requirement",
            "value": "3BHK",
            "change_type": "update",
            "budget_min_inr": 0,
            "budget_max_inr": 0,
            "callback_time_iso": "",
            "timeline_months": 0,
        }
    ],
    "off_topic": False,
    "sentiment": "positive",
    "stage": "discovery",
    "next_action": "continue",
}


def ctx() -> TurnContext:
    return TurnContext(
        call_id="c1",
        customer_text="Actually, make it 3BHK",
        reply_language="en",
        call_state={"reply_language": "en", "detected_language": "en", "customer_record": {"requirement": "2BHK"}},
        history=[
            {"role": "assistant", "content": "Hello!"},
            {"role": "user", "content": "2BHK please"},
            {"role": "assistant", "content": "Great. Budget?"},
        ],
    )


class _NDJSONStream(httpx.AsyncByteStream):
    def __init__(self, payload_text: str, *, chunk_size: int = 9, delay: float = 0.0) -> None:
        self._text = payload_text
        self._chunk_size = chunk_size
        self._delay = delay

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for i in range(0, len(self._text), self._chunk_size):
            if self._delay:
                await asyncio.sleep(self._delay)
            piece = self._text[i : i + self._chunk_size]
            line = json.dumps({"message": {"role": "assistant", "content": piece}, "done": False}) + "\n"
            yield line.encode("utf-8")
        yield (json.dumps({"message": {"role": "assistant", "content": ""}, "done": True}) + "\n").encode("utf-8")


@pytest.mark.asyncio
async def test_ollama_streams_reply_and_parses_turn():
    captured: list[dict] = []
    raw_json = json.dumps(TURN)

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, stream=_NDJSONStream(raw_json))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        brain = OllamaBrain(Settings(_env_file=None, ollama_model="qwen2.5:7b"), client=client)
        pieces: list[str] = []

        async def on_reply(delta: str) -> None:
            pieces.append(delta)

        result = await brain.respond(ctx(), on_reply)

    assert "".join(pieces) == TURN["reply"] and len(pieces) > 1
    assert result.model == "qwen2.5:7b"
    assert result.output.field_updates[0].change_type == "update"
    assert result.first_token_ms is not None

    req = captured[0]
    assert req["model"] == "qwen2.5:7b"
    assert req["stream"] is True
    assert req["format"] == prompts.TURN_SCHEMA
    assert req["messages"][0]["role"] == "system"
    assert "<call_state>" in req["messages"][-1]["content"]


@pytest.mark.asyncio
async def test_ollama_first_token_timeout():
    raw_json = json.dumps(TURN)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_NDJSONStream(raw_json, delay=0.5))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        brain = OllamaBrain(Settings(_env_file=None, ollama_first_token_timeout_s=0.15), client=client)
        with pytest.raises(BrainTimeout):
            await brain.respond(ctx())


@pytest.mark.asyncio
async def test_ollama_summarize_and_compress():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("format") == prompts.SUMMARY_SCHEMA:
            content = json.dumps(
                {
                    "summary": "Customer wants a 3BHK in Pune.",
                    "next_action": "schedule_callback",
                    "sentiment": "positive",
                    "key_facts": ["Prefers 3BHK"],
                }
            )
        else:
            content = "Customer asked for a 3BHK in Pune."
        return httpx.Response(200, json={"message": {"role": "assistant", "content": content}, "done": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        brain = OllamaBrain(Settings(_env_file=None), client=client)
        summary = await brain.summarize("Customer: 3BHK in Pune", {"requirement": "3BHK"})
        compressed = await brain.compress("Customer: 3BHK in Pune")

    assert summary.next_action == "schedule_callback"
    assert summary.key_facts == ["Prefers 3BHK"]
    assert compressed == "Customer asked for a 3BHK in Pune."


def test_make_brain_uses_ollama_as_backup_when_no_anthropic_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr("app.agent.ollama_brain.ollama_available", lambda url, model: True)
    brain = make_brain(Settings(_env_file=None, brain_mode="auto", anthropic_api_key=None))
    assert isinstance(brain, OllamaBrain)
    assert brain.name == "ollama"


def test_make_brain_falls_back_to_mock_when_ollama_unavailable(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr("app.agent.ollama_brain.ollama_available", lambda url, model: False)
    brain = make_brain(Settings(_env_file=None, brain_mode="auto", anthropic_api_key=None))
    assert isinstance(brain, MockBrain)


def test_make_brain_wraps_claude_with_ollama_backup(monkeypatch):
    monkeypatch.setattr("app.agent.ollama_brain.ollama_available", lambda url, model: True)
    brain = make_brain(Settings(_env_file=None, brain_mode="auto", anthropic_api_key="sk-ant-test"))
    assert isinstance(brain, FallbackBrain)
    assert brain.name == "claude"
    assert isinstance(brain.backup, OllamaBrain)


@pytest.mark.asyncio
async def test_fallback_brain_uses_backup_on_final_retry_error():
    class FailingPrimary:
        name = "claude"

        async def respond(self, ctx, on_reply=None, *, fallback=False):
            raise BrainError("API error 529")

        async def summarize(self, transcript, record):
            raise BrainError("API error 529")

        async def compress(self, transcript):
            raise BrainError("API error 529")

    mock_backup = MockBrain(Settings(_env_file=None))
    fb = FallbackBrain(FailingPrimary(), mock_backup)

    # First attempt (fallback=False) re-raises so orchestrator can retry primary.
    with pytest.raises(BrainError):
        await fb.respond(ctx(), fallback=False)

    # Final retry (fallback=True) delegates to backup brain.
    result = await fb.respond(ctx(), fallback=True)
    assert result.output.reply


@pytest.mark.asyncio
async def test_ollama_prevents_premature_schedule_callback():
    premature = {**TURN, "next_action": "schedule_callback"}
    raw_json = json.dumps(premature)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_NDJSONStream(raw_json))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        brain = OllamaBrain(Settings(_env_file=None), client=client)
        result = await brain.respond(ctx())

    assert result.output.next_action == "continue"

