"""Public deployment: dashboard locked behind ADMIN_PASSWORD, visitors limited to browser test calls."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.voice.tts import TTSError, make_tts
from app.security import TTSBudget
from tests.conftest import make_settings


def _app(tmp_path, **kw):
    return create_app(make_settings(tmp_path, admin_password="s3cret-pass", tts_provider="mock", **kw))


def test_dashboard_needs_login(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        assert c.get("/api/auth/me").json() == {"admin": False, "login_required": True}
        for url in ("/api/calls", "/api/leads", "/api/customers", "/api/rules", "/api/analytics/overview"):
            assert c.get(url).status_code == 401, url
        assert c.get("/docs").status_code == 404
        assert c.post("/api/auth/login", json={"password": "nope"}).status_code == 401
        assert c.post("/api/auth/login", json={"password": "s3cret-pass"}).status_code == 200
        assert c.get("/api/auth/me").json()["admin"] is True
        assert c.get("/api/calls").status_code == 200
        c.post("/api/auth/logout")
        assert c.get("/api/calls").status_code == 401


def test_login_attempts_are_rate_limited(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        codes = [c.post("/api/auth/login", json={"password": "x"}).status_code for _ in range(6)]
        assert codes[:5] == [401] * 5 and codes[5] == 429


def test_visitor_can_only_start_browser_calls_with_a_private_identity(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        assert c.post("/api/calls", json={}).status_code == 403  # text API is admin-only
        r = c.post("/api/calls", json={"channel": "browser", "start": False, "customer_phone": "+919876543210"})
        assert r.status_code == 201
        assert "va_visitor" in r.cookies
        call_id = r.json()["call_id"]
        assert c.post(f"/api/calls/{call_id}/turns", json={"text": "hi"}).status_code == 401
        # The phone number typed by a visitor is ignored: no way to load someone else's memory.
        c.post("/api/auth/login", json={"password": "s3cret-pass"})
        cust = c.get(f"/api/calls/{call_id}").json()["customer"]
        assert cust["phone"].startswith("+000") and cust["phone"] != "+919876543210"


def test_same_visitor_keeps_one_identity(tmp_path):
    with TestClient(_app(tmp_path)) as c:
        a = c.post("/api/calls", json={"channel": "browser", "start": False}).json()
        b = c.post("/api/calls", json={"channel": "browser", "start": False}).json()
        assert a["customer_id"] == b["customer_id"]


def test_calls_per_hour_limit(tmp_path):
    with TestClient(_app(tmp_path, public_calls_per_hour=2)) as c:
        body = {"channel": "browser", "start": False}
        assert [c.post("/api/calls", json=body).status_code for _ in range(3)] == [201, 201, 429]


def test_live_feed_needs_admin(tmp_path):
    with TestClient(_app(tmp_path)) as c, c.websocket_connect("/ws/live") as ws:
        try:
            ws.receive_text()
            raise AssertionError("expected close")
        except Exception as e:  # noqa: BLE001
            assert getattr(e, "code", 4401) == 4401


def test_private_mode_is_unchanged(client):
    assert client.get("/api/auth/me").json() == {"admin": True, "login_required": False}
    assert client.get("/api/calls").status_code == 200


def test_tts_budget_falls_back_to_browser_voice(tmp_path):
    import asyncio

    budget = TTSBudget(10)
    chain = make_tts(make_settings(tmp_path, tts_provider="mock"), allow_client_tts=True, sample_rate=16000,
                     budget=budget)

    async def speak(text):
        return [c async for c in chain.synthesize(text, "en")]

    assert asyncio.run(speak("Hello there, friend"))  # spends 19 of 10
    try:
        asyncio.run(speak("Again"))
        raise AssertionError("expected the budget to run out")
    except TTSError:
        pass
