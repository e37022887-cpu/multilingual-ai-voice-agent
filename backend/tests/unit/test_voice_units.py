import asyncio
import base64
import io
import json
import wave

import httpx
import pytest
import websockets

from app.config import Settings
from app.voice.audio import duration_ms, pcm_to_ulaw, resample, rms, tone, ulaw_to_pcm, wav_to_pcm, write_stereo_wav
from app.voice.chunker import SentenceChunker
from app.voice.recorder import CallRecorder
from app.voice.stt import DeepgramSTT, STTEvent, map_languages
from app.voice.tts import ElevenLabsTTS, MockTTS, SarvamTTS, TTSChain, TTSError
from app.voice.twilio_client import compute_signature, dial, stream_twiml, valid_signature
from app.voice.vad import EnergyVAD

SR = 16000


def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


# --- audio ---------------------------------------------------------------------------------------


def test_ulaw_roundtrip_keeps_level():
    pcm = tone(200, 8000)
    back = ulaw_to_pcm(pcm_to_ulaw(pcm))
    assert len(back) == len(pcm)
    assert abs(rms(back) - rms(pcm)) / rms(pcm) < 0.05


def test_resample_lengths():
    pcm = tone(1000, 16000)
    assert duration_ms(resample(pcm, 16000, 8000), 8000) == 1000
    assert len(resample(resample(pcm, 16000, 8000), 8000, 16000)) == len(pcm)


def test_wav_roundtrip(tmp_path):
    left, right = tone(100, SR), tone(50, SR, freq=220)
    path = tmp_path / "x.wav"
    write_stereo_wav(str(path), left, right, SR)
    with wave.open(str(path)) as w:
        assert (w.getnchannels(), w.getframerate(), w.getnframes()) == (2, SR, len(left) // 2)
    mono8k = wav_to_pcm(path.read_bytes(), 8000)
    assert duration_ms(mono8k, 8000) == 100


# --- chunker / VAD / recorder -----------------------------------------------------------------------


def test_chunker_streams_sentences():
    c = SentenceChunker()
    out = []
    for piece in ["Sure, Mr. Sharma", ". I have noted ", "Rs. 50 lakh as your budget. Kya aap", "ko kal call karein? Ok"]:
        out += c.feed(piece)
    assert out == ["Sure, Mr. Sharma.", "I have noted Rs. 50 lakh as your budget.", "Kya aapko kal call karein?"]
    assert c.flush() == ["Ok"]
    assert SentenceChunker().feed("नमस्ते राहुल जी। आपका बजट कितना है? ") == ["नमस्ते राहुल जी।", "आपका बजट कितना है?"]


def test_chunker_cuts_long_sentences_at_commas():
    c = SentenceChunker(max_chars=40)
    out = c.feed("We have options in Baner, Wakad, Hinjewadi and Kharadi, all within your budget range")
    assert out and all(len(s) <= 40 for s in out)


def test_vad_start_end_and_echo_guard():
    vad = EnergyVAD(SR, threshold=500, min_speech_ms=60, hangover_ms=100)
    loud, quiet = tone(20, SR, amplitude=5000), bytes(640)
    events = [vad.process(loud) for _ in range(4)]
    assert [e.type for e in events if e] == ["speech_start"]
    events = [vad.process(quiet) for _ in range(6)]
    assert [e.type for e in events if e] == ["speech_end"]
    vad.set_echo_guard(True)
    medium = tone(20, SR, amplitude=1000)  # rms ~707: speech normally, echo while the agent talks
    assert all(vad.process(medium) is None for _ in range(5))


def test_recorder_places_and_cuts_agent_audio(tmp_path):
    rec = CallRecorder(SR)
    rec.add_caller(bytes(3200))  # 100 ms
    rec.add_agent(b"\x01\x00" * 1600)  # agent starts at 100 ms
    assert len(rec.agent) == 3200 + 3200
    rec.add_caller(bytes(1600))  # caller interrupts at 150 ms
    rec.cut_agent()
    assert len(rec.agent) == 4800
    assert rec.save(tmp_path / "r.wav").exists()


# --- STT: Deepgram against a local fake server --------------------------------------------------------


@pytest.mark.asyncio
async def test_deepgram_stt_parses_results():
    seen = {}

    async def handler(ws):
        seen["auth"] = ws.request.headers.get("Authorization")
        seen["path"] = ws.request.path
        audio = await ws.recv()
        seen["audio"] = len(audio)
        msgs = [
            {"type": "SpeechStarted", "channel": [0], "timestamp": 0.1},
            {"type": "Results", "is_final": False, "speech_final": False,
             "channel": {"alternatives": [{"transcript": "mujhe", "confidence": 0.8, "words": []}]}},
            {"type": "Results", "is_final": True, "speech_final": False,
             "channel": {"alternatives": [{"transcript": "mujhe 2BHK", "confidence": 0.9, "words": [
                 {"word": "mujhe", "start": 0.2, "end": 0.5, "confidence": 0.9, "language": "hi"},
                 {"word": "2BHK", "start": 0.5, "end": 0.9, "confidence": 0.9, "language": "en"}]}]}},
            {"type": "Results", "is_final": True, "speech_final": True,
             "channel": {"alternatives": [{"transcript": "chahiye", "confidence": 0.7, "words": [
                 {"word": "chahiye", "start": 1.0, "end": 1.4, "confidence": 0.7, "language": "hi"}]}]}},
            {"type": "UtteranceEnd", "channel": [0, 1], "last_word_end": 1.4},  # already flushed: ignored
        ]
        for m in msgs:
            await ws.send(json.dumps(m))
        try:
            async for raw in ws:
                if isinstance(raw, str) and json.loads(raw).get("type") == "CloseStream":
                    seen["closed"] = True
                    break
        except websockets.ConnectionClosed:
            pass

    async with websockets.serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        stt = DeepgramSTT(settings(deepgram_api_key="k", deepgram_url=f"ws://127.0.0.1:{port}/v1/listen"), SR)
        events: list[STTEvent] = []

        async def on_event(ev):
            events.append(ev)

        await stt.start(on_event)
        await stt.send_audio(bytes(640))
        for _ in range(100):
            if any(e.type == "final" for e in events):
                break
            await asyncio.sleep(0.02)
        await stt.close()
        await asyncio.sleep(0.05)

    assert seen["auth"] == "Token k"
    assert "language=multi" in seen["path"] and "model=nova-3" in seen["path"] and "sample_rate=16000" in seen["path"]
    assert seen["audio"] == 640
    assert [e.type for e in events] == ["speech_started", "interim", "final"]
    final = events[-1]
    assert final.text == "mujhe 2BHK chahiye"
    assert final.language == "hinglish"
    assert (final.start_ms, final.end_ms) == (200, 1400)
    assert final.confidence == pytest.approx(0.8)


def test_map_languages():
    assert map_languages(["hi", "hi"], "मुझे फ्लैट चाहिए") == "hi"
    assert map_languages(["en"], "I want a flat") == "en"
    assert map_languages([], "x") is None


# --- TTS -------------------------------------------------------------------------------------------------


def _wav_b64(pcm: bytes, rate: int) -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(pcm)
    return base64.b64encode(buf.getvalue()).decode()


@pytest.mark.asyncio
async def test_sarvam_request_and_decoding():
    captured = {}

    def handler(req: httpx.Request):
        captured["body"] = json.loads(req.content)
        captured["key"] = req.headers.get("api-subscription-key")
        return httpx.Response(200, json={"request_id": "r", "audios": [_wav_b64(tone(300, 22050), 22050)]})

    tts = SarvamTTS(settings(sarvam_api_key="sk"), SR, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    chunks = [c async for c in tts.synthesize("नमस्ते", "hi")]
    assert captured["key"] == "sk"
    body = captured["body"]
    assert body["language_code"] == "hi-IN" and body["model"] == "bulbul:v3" and body["speaker"] == "ishita"
    assert body["speech_sample_rate"] == SR and body["output_audio_codec"] == "wav"
    assert duration_ms(b"".join(chunks), SR) == 300 and len(chunks) == 3


@pytest.mark.asyncio
async def test_sarvam_language_codes():
    tts = SarvamTTS(settings(sarvam_api_key="sk"), SR)
    assert tts._language_code("en", "Hello") == "en-IN"
    assert tts._language_code("hinglish", "Aapka budget kitna hai?") == "en-IN"
    assert tts._language_code("en", "ठीक है") == "hi-IN"


@pytest.mark.asyncio
async def test_elevenlabs_streams_pcm():
    def handler(req: httpx.Request):
        assert req.url.params["output_format"] == "pcm_16000"
        assert req.headers["xi-api-key"] == "ek"
        return httpx.Response(200, content=tone(250, 16000))

    tts = ElevenLabsTTS(settings(elevenlabs_api_key="ek"), SR, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    pcm = b"".join([c async for c in tts.synthesize("hi", "en")])
    assert duration_ms(pcm, SR) == 250


@pytest.mark.asyncio
async def test_tts_chain_falls_back():
    failing = SarvamTTS(settings(sarvam_api_key="sk"), SR,
                        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom"))))
    chain = TTSChain([failing, MockTTS(SR)], allow_client_tts=False)
    out = [p async for p, _ in chain.synthesize("hello there", "en")]
    assert set(out) == {"mock"} and chain.failures == {"sarvam": 1}
    with pytest.raises(TTSError):
        _ = [c async for c in TTSChain([failing], allow_client_tts=True).synthesize("x", "en")]


# --- Twilio helpers ----------------------------------------------------------------------------------------


def test_twilio_signature_and_twiml():
    params = {"CallSid": "CA1", "From": "+911"}
    sig = compute_signature("tok", "https://x.ngrok.app/api/twilio/voice", params)
    assert valid_signature("tok", "https://x.ngrok.app/api/twilio/voice", params, sig)
    assert not valid_signature("tok", "https://x.ngrok.app/api/twilio/voice", params | {"From": "+912"}, sig)
    twiml = stream_twiml("wss://x/ws/twilio", "abc")
    assert '<Stream url="wss://x/ws/twilio"><Parameter name="call_id" value="abc"/>' in twiml and "<Hangup/>" in twiml


@pytest.mark.asyncio
async def test_twilio_dial():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"] = str(req.url)
        seen["form"] = req.content.decode()
        seen["auth"] = req.headers["authorization"]
        return httpx.Response(201, json={"sid": "CA123"})

    s = settings(twilio_account_sid="AC1", twilio_auth_token="t", twilio_phone_number="+15550001111")
    sid = await dial(s, "+919800000000", "https://p/api/twilio/voice?call_id=1", "https://p/api/twilio/status?call_id=1",
                     client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert sid == "CA123"
    assert seen["url"].endswith("/Accounts/AC1/Calls.json")
    assert "To=%2B919800000000" in seen["form"] and "StatusCallbackEvent=answered" in seen["form"]
    assert seen["auth"].startswith("Basic ")


def test_recorder_without_caller_audio_keeps_agent_speech(monkeypatch):
    """Typed calls (microphone off) send no caller audio; agent speech must still be recorded."""
    import app.voice.recorder as rec_mod
    from app.voice.recorder import CallRecorder

    clock = {"t": 100.0}
    monkeypatch.setattr(rec_mod.time, "monotonic", lambda: clock["t"])
    r = CallRecorder(16000)
    r.add_agent(b"\x01\x00" * 16000)  # 1 s greeting at t=0
    clock["t"] += 5  # caller types for 5 s
    r.add_agent(b"\x02\x00" * 8000)  # reply placed at 5 s
    clock["t"] += 0.25
    r.cut_agent()  # barge-in 0.25 s into the reply
    assert len(r.agent) == int(5.25 * 16000) * 2
    assert r.agent[:2] == b"\x01\x00" and r.agent[5 * 32000 : 5 * 32000 + 2] == b"\x02\x00"
