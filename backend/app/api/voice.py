"""Voice endpoints: browser audio WebSocket, Twilio webhooks and Twilio media stream."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.orchestrator import CallEndedError, CallSession
from app.config import Settings
from app.security import public_mode, ws_is_admin
from app.db.models import Call
from app.db.session import get_db
from app.services.store import create_call
from app.voice.audio import resample, ulaw_to_pcm
from app.voice.call_loop import VoiceCall
from app.voice.stt import make_stt
from app.voice.transports import BrowserTransport, TwilioTransport
from app.voice.tts import make_tts
from app.voice.twilio_client import stream_twiml, valid_signature

log = logging.getLogger(__name__)
router = APIRouter(tags=["voice"])

TERMINAL = ("completed", "failed", "dropped")


async def _load(app: Any, call_id: str) -> CallSession:
    return await app.state.registry.get_or_load(call_id, app.state.brain, app.state.settings, app.state.bus)


def _public_base(request: Request, settings: Settings) -> str:
    if settings.public_base_url:
        return settings.public_base_url.rstrip("/")
    return f"{request.url.scheme}://{request.url.netloc}"


def _ws_base(http_base: str) -> str:
    return "wss://" + http_base[len("https://"):] if http_base.startswith("https://") else "ws://" + http_base.split("://", 1)[-1]


# --- Browser ------------------------------------------------------------------------------------------


@router.websocket("/ws/call/{call_id}")
async def browser_call(ws: WebSocket, call_id: str) -> None:
    """Browser voice call. Create the call with POST /api/calls {"channel": "browser",
    "start": false}, connect here, then send {"type": "start", "stt": "server"|"browser",
    "tts": "server"|"browser"} followed by binary PCM16 16 kHz mono microphone audio."""
    await ws.accept()
    app = ws.app
    settings: Settings = app.state.settings
    try:
        session = await _load(app, call_id)
    except KeyError:
        await ws.send_json({"type": "error", "error": "call not found"})
        await ws.close(code=4404)
        return
    except CallEndedError:
        await ws.send_json({"type": "error", "error": "call has already ended"})
        await ws.close(code=4409)
        return
    if session.started_at is not None:
        await ws.send_json({"type": "error", "error": "call already started; create it with start=false"})
        await ws.close(code=4409)
        return

    try:
        async with asyncio.timeout(15):
            first = await ws.receive_json()
    except (TimeoutError, WebSocketDisconnect, json.JSONDecodeError, KeyError):
        with contextlib.suppress(Exception):
            await ws.close(code=4400)
        return
    if first.get("type") != "start":
        await ws.send_json({"type": "error", "error": "first message must be {\"type\": \"start\"}"})
        await ws.close(code=4400)
        return

    sr = settings.sample_rate
    try:
        client_stt = first.get("stt") == "browser"
        stt = make_stt(settings.model_copy(update={"stt_provider": "browser"}) if client_stt else settings,
                       client_can_recognize=True, sample_rate=sr)
        tts = None if first.get("tts") == "browser" else make_tts(
            settings, allow_client_tts=True, sample_rate=sr, budget=app.state.tts_budget)
    except ValueError as e:
        await ws.send_json({"type": "error", "error": str(e)})
        await ws.close(code=4400)
        return

    transport = BrowserTransport(ws)
    call = VoiceCall(session, transport, stt, tts, settings, app.state.bus,
                     on_ended=_discard(app, call_id))
    runner = asyncio.create_task(call.run())
    limit = settings.public_max_call_seconds if public_mode(settings) and not ws_is_admin(ws) else 0
    watchdog = asyncio.create_task(_time_limit(call, limit)) if limit else None
    try:
        await _pump_browser(ws, call)
    finally:
        if watchdog:
            watchdog.cancel()
        transport.closed = True
        # Shielded: if the server cancels this handler (client vanished), still finish the
        # call record, save the recording and run the summary.
        await _shielded(call.shutdown())
        runner.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await runner
        with contextlib.suppress(Exception):
            await ws.close()


async def _pump_browser(ws: WebSocket, call: VoiceCall) -> None:
    closed_wait = asyncio.create_task(call.closed.wait())
    try:
        while True:
            recv = asyncio.create_task(ws.receive())
            done, _ = await asyncio.wait({recv, closed_wait}, return_when=asyncio.FIRST_COMPLETED)
            if closed_wait in done:
                recv.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await recv
                return
            msg = recv.result()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes") is not None:
                await call.on_caller_audio(msg["bytes"])
            elif msg.get("text") is not None:
                try:
                    data = json.loads(msg["text"])
                except json.JSONDecodeError:
                    continue
                if isinstance(data, dict):
                    await call.on_client_message(data)
    except WebSocketDisconnect:
        return
    finally:
        closed_wait.cancel()


_cleanup_tasks: set[asyncio.Task] = set()


async def _shielded(coro) -> None:
    task = asyncio.create_task(coro)
    _cleanup_tasks.add(task)
    task.add_done_callback(_cleanup_tasks.discard)
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.shield(task)


async def _time_limit(call: VoiceCall, seconds: int) -> None:
    """Public test calls have a maximum length; end them politely when it's reached."""
    await asyncio.sleep(seconds)
    if not call.session.ended:
        await call.session.log_event("time_limit", seconds=seconds)
        await call.hangup()


def _discard(app: Any, call_id: str):
    async def _cb() -> None:
        app.state.registry.discard(call_id)

    return _cb


# --- Twilio webhooks ------------------------------------------------------------------------------------


async def _twilio_params(request: Request, settings: Settings) -> dict[str, str]:
    form = await request.form()
    params = {k: str(v) for k, v in form.items()}
    if settings.twilio_validate_signature and settings.twilio_auth_token:
        url = _public_base(request, settings) + request.url.path + (f"?{request.url.query}" if request.url.query else "")
        if not valid_signature(settings.twilio_auth_token, url, params, request.headers.get("X-Twilio-Signature")):
            raise HTTPException(403, "invalid Twilio signature")
    return params


@router.post("/api/twilio/voice", include_in_schema=True)
async def twilio_voice(request: Request, call_id: str | None = None, db: AsyncSession = Depends(get_db)) -> Response:
    """Twilio 'A call comes in' webhook (inbound) and the answer URL for outbound calls."""
    settings: Settings = request.app.state.settings
    params = await _twilio_params(request, settings)
    if call_id:
        call = await db.get(Call, call_id)
        if call is None:
            raise HTTPException(404, "call not found")
    else:
        call = await create_call(db, direction="inbound", channel="twilio", phone=params.get("From"),
                                 metadata={"twilio_call_sid": params.get("CallSid"), "to": params.get("To")})
    call.metadata_ = {**(call.metadata_ or {}), "twilio_call_sid": params.get("CallSid")}
    call.status = "ringing" if call.status == "queued" else call.status
    await db.commit()
    ws_url = _ws_base(_public_base(request, settings)) + "/ws/twilio"
    return Response(stream_twiml(ws_url, call.id), media_type="application/xml")


@router.post("/api/twilio/status")
async def twilio_status(request: Request, call_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    """Call status callback: records no-answer / busy / failed for calls that never connected."""
    settings: Settings = request.app.state.settings
    params = await _twilio_params(request, settings)
    status = params.get("CallStatus", "")
    call = await db.get(Call, call_id)
    if call is None:
        raise HTTPException(404, "call not found")
    if status in ("no-answer", "busy", "failed", "canceled") and call.status not in TERMINAL and call.started_at is None:
        call.status = "failed"
        call.failure_reason = "NO_ANSWER"
        call.metadata_ = {**(call.metadata_ or {}), "twilio_status": status}
        await db.commit()
        request.app.state.bus.publish({"type": "call_ended", "call_id": call_id, "status": "failed",
                                       "outcome": None, "failure_reason": "NO_ANSWER"})
    elif status == "ringing" and call.status == "queued":
        call.status = "ringing"
        await db.commit()
    return {"ok": True}


# --- Twilio media stream ----------------------------------------------------------------------------------


@router.websocket("/ws/twilio")
async def twilio_stream(ws: WebSocket) -> None:
    await ws.accept()
    app = ws.app
    settings: Settings = app.state.settings
    sr = settings.sample_rate
    transport = TwilioTransport(ws, sr)
    call: VoiceCall | None = None
    runner: asyncio.Task | None = None
    closer: asyncio.Task | None = None
    try:
        while True:
            try:
                raw = await ws.receive_text()
            except (WebSocketDisconnect, RuntimeError):
                break  # caller hung up, or we closed the stream after the goodbye
            msg = json.loads(raw)
            event = msg.get("event")
            if event == "start":
                start = msg.get("start") or {}
                transport.stream_sid = start.get("streamSid") or msg.get("streamSid")
                call_id = (start.get("customParameters") or {}).get("call_id")
                try:
                    session = await _load(app, call_id)
                    stt = make_stt(settings, client_can_recognize=False, sample_rate=sr)
                    tts = make_tts(settings, allow_client_tts=False, sample_rate=sr)
                except (KeyError, CallEndedError, ValueError) as e:
                    log.error("cannot start Twilio stream for call %s: %s", call_id, e)
                    break
                call = VoiceCall(session, transport, stt, tts, settings, app.state.bus, on_ended=_discard(app, call_id))
                runner = asyncio.create_task(call.run())
                closer = asyncio.create_task(_close_when_done(ws, call))
            elif event == "media" and call is not None:
                payload = base64.b64decode((msg.get("media") or {}).get("payload", ""))
                await call.on_caller_audio(resample(ulaw_to_pcm(payload), TwilioTransport.TWILIO_RATE, sr))
            elif event == "mark" and call is not None and call.speaker is not None:
                with contextlib.suppress(ValueError, TypeError):
                    call.speaker.ack(int((msg.get("mark") or {}).get("name")))
            elif event == "stop":
                break
    finally:
        transport.closed = True
        if call is not None:
            await _shielded(call.shutdown())
        if closer is not None:
            closer.cancel()
        if runner is not None:
            runner.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await runner
        with contextlib.suppress(Exception):
            await ws.close()


async def _close_when_done(ws: WebSocket, call: VoiceCall) -> None:
    """When the agent ends the call, closing the stream makes Twilio run <Hangup/>."""
    await call.closed.wait()
    with contextlib.suppress(Exception):
        await ws.close()
