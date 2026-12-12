"""End-to-end voice calls over the browser WebSocket and the Twilio media stream, with the mock
brain, mock TTS (a tone) and browser/mock STT (text injected the way the browser sends it)."""

from __future__ import annotations

import base64
import json
import struct
import time
import wave

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.voice.audio import tone
from tests.conftest import make_settings


def make_client(tmp_path, **kw) -> TestClient:
    s = make_settings(tmp_path, **({"tts_provider": "mock", "stt_provider": "browser", "silence_timeout_s": 60} | kw))
    return TestClient(create_app(s))


class Phone:
    """A scripted browser: reads server messages, acks playback, and records what it saw."""

    def __init__(self, ws, auto_ack: bool = True) -> None:
        self.ws = ws
        self.auto_ack = auto_ack
        self.log: list[dict] = []
        self.audio_frames: list[tuple[int, int]] = []  # (mark, bytes)

    def next(self) -> dict:
        msg = self.ws.receive()
        if msg.get("bytes") is not None:
            mark = struct.unpack("<I", msg["bytes"][:4])[0]
            self.audio_frames.append((mark, len(msg["bytes"]) - 4))
            data = {"type": "_audio", "mark": mark}
        elif msg.get("text") is not None:
            data = json.loads(msg["text"])
        else:
            data = {"type": "_closed"}
        self.log.append(data)
        if self.auto_ack and data["type"] in ("audio_end", "speak"):
            self.ws.send_json({"type": "playback_mark", "mark": data["mark"]})
        return data

    def until(self, kind: str, limit: int = 300) -> dict:
        for _ in range(limit):
            m = self.next()
            if m["type"] == kind:
                return m
            if m["type"] in ("_closed",):
                break
        raise AssertionError(f"never got {kind}; saw {[x['type'] for x in self.log[-15:]]}")

    def say(self, text: str, **kw) -> None:
        self.ws.send_json({"type": "transcript_final", "text": text, "confidence": 0.95, **kw})

    def agent_lines(self) -> list[str]:
        return [m["text"] for m in self.log if m["type"] == "agent_text"]


def new_browser_call(client: TestClient, **body) -> str:
    r = client.post("/api/calls", json={"channel": "browser", "start": False, **body})
    assert r.status_code == 201, r.text
    assert r.json()["greeting"] is None
    return r.json()["call_id"]


def wait_for(client: TestClient, call_id: str, pred, timeout: float = 5.0) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        d = client.get(f"/api/calls/{call_id}").json()
        if pred(d):
            return d
        time.sleep(0.05)
    raise AssertionError(f"condition not met: {d['status']} {d.get('failure_reason')} rec={d.get('recording_path')} summary={bool(d.get('summary'))}")


def test_browser_call_full_conversation(tmp_path):
    with make_client(tmp_path) as client:
        cid = new_browser_call(client, customer_phone="+917000000001")
        with client.websocket_connect(f"/ws/call/{cid}") as ws:
            phone = Phone(ws)
            ws.send_json({"type": "start", "stt": "browser"})
            ready = phone.until("ready")
            assert ready["stt"] == "browser" and ready["tts"] == "mock" and ready["sample_rate"] == 16000
            assert "Horizon Realty" in phone.until("agent_text")["text"]
            phone.until("audio_end")
            # the browser streams microphone audio too (for the recording)
            for _ in range(10):
                ws.send_bytes(tone(20, 16000, amplitude=200))

            phone.say("Hi, my name is Rahul Sharma")
            assert phone.until("transcript_final")["text"] == "Hi, my name is Rahul Sharma"
            phone.until("audio_end")
            upd = phone.until("lead_update")
            assert upd["lead"]["name"] == "Rahul Sharma"

            for line in ["I want a 2BHK in Pune", "My budget is 60 lakh", "within 3 months", "very interested, want to visit soon"]:
                phone.say(line)
                phone.until("lead_update")
            phone.say("tomorrow 5pm works")
            ended = phone.until("call_ended")
            assert ended["outcome"] == "qualified" and ended["status"] == "completed"
            assert any("Our property expert will call you" in t for t in phone.agent_lines())
            assert phone.audio_frames and all(n > 0 for _, n in phone.audio_frames)

        d = wait_for(client, cid, lambda d: d["recording_path"] and d["summary"])
        assert d["channel"] == "browser" and d["lead"]["tier"] == "HOT"
        assert any(e["type"] == "turn_latency" for e in d["events"])
        rec = client.get(f"/api/calls/{cid}/recording")
        assert rec.status_code == 200 and rec.headers["content-type"] == "audio/wav"
        path = tmp_path / "storage" / d["recording_path"]
        with wave.open(str(path)) as w:
            assert w.getnchannels() == 2 and w.getnframes() > 0


def test_barge_in_trims_agent_turn(tmp_path):
    with make_client(tmp_path) as client:
        cid = new_browser_call(client)
        with client.websocket_connect(f"/ws/call/{cid}") as ws:
            phone = Phone(ws, auto_ack=False)
            ws.send_json({"type": "start", "stt": "browser"})
            greet = phone.until("audio_end")
            ws.send_json({"type": "playback_mark", "mark": greet["mark"]})
            phone.until("state")  # back to listening

            phone.say("Hi, I am Tara")
            first = phone.until("audio_end")  # "Thanks, Tara."
            second = phone.until("audio_end")  # the next question, not played yet
            ws.send_json({"type": "playback_mark", "mark": first["mark"]})
            ws.send_json({"type": "barge_in", "mark": second["mark"], "played_ms": 0})
            phone.until("clear_audio")
            phone.say("2BHK in Pune")
            phone.until("lead_update")
            ws.send_json({"type": "hangup"})
            phone.until("call_ended")

        d = wait_for(client, cid, lambda d: d["status"] == "completed")
        cut = [t for t in d["turns"] if t["interrupted"]]
        assert len(cut) == 1 and cut[0]["text"] == "Thanks, Tara. …"
        assert d["interruptions"] == 1
        assert any(e["type"] == "barge_in" and "What kind of property" in e["payload"]["full_reply"] for e in d["events"])


def test_speech_start_during_playback_barges_in(tmp_path):
    with make_client(tmp_path) as client:
        cid = new_browser_call(client)
        with client.websocket_connect(f"/ws/call/{cid}") as ws:
            phone = Phone(ws, auto_ack=False)
            ws.send_json({"type": "start", "stt": "browser"})
            phone.until("audio_end")
            ws.send_json({"type": "speech_started"})  # client VAD fired while the greeting plays
            phone.until("clear_audio")
            ws.send_json({"type": "hangup"})
            phone.until("call_ended")
        d = wait_for(client, cid, lambda d: d["status"] == "completed")
        assert d["interruptions"] == 1 and d["turns"][0]["interrupted"]


def test_silence_timeout_over_voice(tmp_path):
    with make_client(tmp_path, max_silence_reprompts=1) as client:
        client.app.state.settings.silence_timeout_s = 0.3
        cid = new_browser_call(client)
        with client.websocket_connect(f"/ws/call/{cid}") as ws:
            phone = Phone(ws)
            ws.send_json({"type": "start", "stt": "browser"})
            ended = phone.until("call_ended", limit=500)
            assert ended["failure_reason"] == "SILENCE_TIMEOUT" and ended["status"] == "failed"
            lines = phone.agent_lines()
            assert any("still there" in t for t in lines) and any("disconnected" in t for t in lines)


def test_dropped_call(tmp_path):
    with make_client(tmp_path) as client:
        cid = new_browser_call(client)
        with client.websocket_connect(f"/ws/call/{cid}") as ws:
            phone = Phone(ws)
            ws.send_json({"type": "start", "stt": "browser"})
            phone.until("audio_end")
            phone.say("I'm Ira, looking for a 2BHK")
            phone.until("lead_update")
        d = wait_for(client, cid, lambda d: d["status"] == "dropped")
        assert d["failure_reason"] == "DROPPED" and d["lead"]["requirement"] == "2BHK"


def test_browser_tts_mode_and_hindi(tmp_path):
    with make_client(tmp_path) as client:
        cid = new_browser_call(client)
        with client.websocket_connect(f"/ws/call/{cid}") as ws:
            phone = Phone(ws)
            ws.send_json({"type": "start", "stt": "browser", "tts": "browser"})
            assert phone.until("ready")["tts"] == "browser"
            phone.until("speak")
            phone.say("मेरा नाम सुरेश है")
            phone.until("transcript_final")
            speak = phone.until("speak")
            assert speak["language"] == "hi"
            upd = phone.until("lead_update")
            assert upd["language"] == "hi" and upd["lead"]["name"] == "सुरेश"
            ws.send_json({"type": "hangup"})
            phone.until("call_ended")
            assert not phone.audio_frames  # browser speaks; no audio sent


def test_ws_rejects_started_or_unknown_calls(tmp_path):
    with make_client(tmp_path) as client:
        with client.websocket_connect("/ws/call/nope") as ws:
            assert ws.receive_json()["error"] == "call not found"
        started = client.post("/api/calls", json={"channel": "text"}).json()["call_id"]
        with client.websocket_connect(f"/ws/call/{started}") as ws:
            assert "already started" in ws.receive_json()["error"]
        cid = new_browser_call(client)
        with client.websocket_connect(f"/ws/call/{cid}") as ws:
            ws.send_json({"type": "hello"})
            assert "first message" in ws.receive_json()["error"]


# --- Twilio ----------------------------------------------------------------------------------------------


def test_twilio_inbound_webhook_and_media_stream(tmp_path):
    with make_client(tmp_path, stt_provider="mock") as client:
        r = client.post("/api/twilio/voice", data={"CallSid": "CA9", "From": "+919999999999", "To": "+15550001111"})
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
        twiml = r.text
        assert 'url="ws://testserver/ws/twilio"' in twiml
        cid = twiml.split('name="call_id" value="')[1].split('"')[0]
        call = client.get(f"/api/calls/{cid}").json()
        assert call["channel"] == "twilio" and call["direction"] == "inbound" and call["customer"]["phone"] == "+919999999999"

        with client.websocket_connect("/ws/twilio") as ws:
            ws.send_json({"event": "connected", "protocol": "Call", "version": "1.0.0"})
            ws.send_json({"event": "start", "sequenceNumber": "1", "streamSid": "MZ1",
                          "start": {"streamSid": "MZ1", "callSid": "CA9", "customParameters": {"call_id": cid},
                                    "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000, "channels": 1}}})
            media, mark = [], None
            for _ in range(200):
                m = ws.receive_json()
                assert m["streamSid"] == "MZ1"
                if m["event"] == "media":
                    media.append(base64.b64decode(m["media"]["payload"]))
                elif m["event"] == "mark":
                    mark = m["mark"]["name"]
                    break
            assert media and all(len(p) == 800 for p in media[:-1])  # 100 ms of 8 kHz mu-law
            ws.send_json({"event": "mark", "streamSid": "MZ1", "mark": {"name": mark}})
            silence = base64.b64encode(b"\xff" * 160).decode()
            for _ in range(5):
                ws.send_json({"event": "media", "streamSid": "MZ1", "media": {"payload": silence}})
            ws.send_json({"event": "stop", "streamSid": "MZ1"})

        d = wait_for(client, cid, lambda d: d["status"] == "dropped" and d["recording_path"])
        assert d["failure_reason"] == "DROPPED"


def test_twilio_status_no_answer(tmp_path):
    with make_client(tmp_path) as client:
        cid = client.post("/api/calls", json={"channel": "twilio", "start": False}).json()["call_id"]
        client.post(f"/api/twilio/status?call_id={cid}", data={"CallStatus": "ringing"})
        assert client.get(f"/api/calls/{cid}").json()["status"] == "ringing"
        client.post(f"/api/twilio/status?call_id={cid}", data={"CallStatus": "no-answer"})
        d = client.get(f"/api/calls/{cid}").json()
        assert d["status"] == "failed" and d["failure_reason"] == "NO_ANSWER"


def test_twilio_signature_is_enforced(tmp_path):
    with make_client(tmp_path, twilio_auth_token="secret", public_base_url="https://abc.ngrok.app") as client:
        assert client.post("/api/twilio/voice", data={"From": "+911"}).status_code == 403
        from app.voice.twilio_client import compute_signature

        sig = compute_signature("secret", "https://abc.ngrok.app/api/twilio/voice", {"From": "+911"})
        r = client.post("/api/twilio/voice", data={"From": "+911"}, headers={"X-Twilio-Signature": sig})
        assert r.status_code == 200 and "wss://abc.ngrok.app/ws/twilio" in r.text


def test_twilio_outbound_without_config_fails_cleanly(tmp_path):
    with make_client(tmp_path) as client:
        r = client.post("/api/calls/outbound", json={"customer_phone": "+918888888888", "channel": "twilio"})
        assert r.status_code == 502
        calls = client.get("/api/calls").json()["items"]
        assert calls[0]["status"] == "failed" and calls[0]["failure_reason"] == "NO_ANSWER"


def test_twilio_stream_without_server_stt_refuses(tmp_path):
    with make_client(tmp_path) as client:  # stt_provider=browser: phones can't do browser STT
        cid = client.post("/api/calls", json={"channel": "twilio", "start": False}).json()["call_id"]
        with client.websocket_connect("/ws/twilio") as ws:
            ws.send_json({"event": "start", "start": {"streamSid": "MZ2", "customParameters": {"call_id": cid}}})
            with pytest.raises(Exception):
                ws.receive_json()
