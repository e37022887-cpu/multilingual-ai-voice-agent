"""ClaudeBrain against a fake Anthropic client: checks the request shape and the streaming
reply extraction without network access or an API key."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.agent.brain import BrainTimeout, ClaudeBrain, TurnContext
from app.config import Settings

TURN = {
    "reply": "Sure, 3BHK then. What's your budget?",
    "reply_romanized": "",
    "language": "en",
    "intent": "change_requirement",
    "field_updates": [{"field": "requirement", "value": "3BHK", "change_type": "update", "budget_min_inr": 0,
                       "budget_max_inr": 0, "callback_time_iso": "", "timeline_months": 0}],
    "off_topic": False,
    "sentiment": "positive",
    "stage": "discovery",
    "next_action": "continue",
}


class FakeStream:
    def __init__(self, text: str, delay: float = 0.0, stop_reason: str = "end_turn") -> None:
        self.text, self.delay, self.stop_reason = text, delay, stop_reason

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    async def _chunks(self):
        for i in range(0, len(self.text), 7):
            await asyncio.sleep(self.delay)
            yield self.text[i : i + 7]

    @property
    def text_stream(self):
        return self._chunks

    async def get_final_message(self):
        return SimpleNamespace(stop_reason=self.stop_reason, model="claude-sonnet-5-5",
                               content=[SimpleNamespace(type="text", text=self.text)])


class FakeClient:
    def __init__(self, stream: FakeStream) -> None:
        self.calls: list[dict] = []
        self._stream = stream
        outer = self

        class Msgs:
            def stream(self, **kw):
                outer.calls.append(kw)
                return outer._stream

        self.messages = Msgs()
        self.beta = SimpleNamespace(messages=Msgs())


def ctx() -> TurnContext:
    return TurnContext(
        call_id="c1", customer_text="Actually, make it 3BHK", reply_language="en",
        call_state={"reply_language": "en", "detected_language": "en", "customer_record": {"requirement": "2BHK"}},
        history=[{"role": "assistant", "content": "Hello!"}, {"role": "user", "content": "2BHK please"},
                 {"role": "assistant", "content": "Great. Budget?"}],
    )


@pytest.mark.asyncio
async def test_streams_reply_and_parses_turn():
    client = FakeClient(FakeStream(json.dumps(TURN)))
    brain = ClaudeBrain(Settings(_env_file=None, llm_server_fallback=True), client=client)  # type: ignore[arg-type]
    pieces: list[str] = []

    async def on_reply(d: str) -> None:
        pieces.append(d)

    result = await brain.respond(ctx(), on_reply)
    assert "".join(pieces) == TURN["reply"] and len(pieces) > 1, "reply must stream in pieces"
    assert result.output.field_updates[0].change_type == "update"
    assert result.first_token_ms is not None

    req = client.calls[0]
    assert req["model"] == "claude-sonnet-5-5"
    assert req["thinking"] == {"type": "between_tools"}
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["output_config"]["effort"] == "low"
    assert req["fallbacks"] == "default" and req["betas"] == ["server-side-fallback-2026-07-01"]
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"}
    msgs = req["messages"]
    assert msgs[0]["role"] == "user" and [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant", "user"]
    assert "<call_state>" in msgs[-1]["content"] and "Actually, make it 3BHK" in msgs[-1]["content"]


@pytest.mark.asyncio
async def test_fallback_model_drops_sonnet_only_thinking():
    client = FakeClient(FakeStream(json.dumps(TURN)))
    brain = ClaudeBrain(Settings(_env_file=None), client=client)  # type: ignore[arg-type]
    await brain.respond(ctx(), fallback=True)
    req = client.calls[0]
    assert req["model"] == "claude-haiku-5-5"
    assert "thinking" not in req and "fallbacks" not in req


@pytest.mark.asyncio
async def test_first_token_timeout():
    client = FakeClient(FakeStream(json.dumps(TURN), delay=0.5))
    brain = ClaudeBrain(Settings(_env_file=None, llm_first_token_timeout_s=0.2), client=client)  # type: ignore[arg-type]
    with pytest.raises(BrainTimeout):
        await brain.respond(ctx())


@pytest.mark.asyncio
async def test_refusal_returns_safe_reply():
    client = FakeClient(FakeStream("", stop_reason="refusal"))
    brain = ClaudeBrain(Settings(_env_file=None), client=client)  # type: ignore[arg-type]
    result = await brain.respond(ctx())
    assert result.refused and result.output.reply
