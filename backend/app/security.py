"""Public-deployment protection. Active only when ADMIN_PASSWORD is set ("public mode").

- Admin session: a signed, HttpOnly cookie after logging in with ADMIN_PASSWORD. Everything except
  starting a browser test call needs it: dashboard data, recordings, rules, live feed, text API.
- Visitors: each browser gets a random visitor cookie. Its calls use a caller identity derived from
  it, so the agent remembers a visitor across calls but no one can pull up someone else's details
  by typing their phone number.
- Limits: calls per visitor per hour, concurrent calls, call length, and a daily budget of
  characters sent to paid text-to-speech (after which calls use the browser's own voice).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from datetime import UTC, datetime

from fastapi import HTTPException, Request, WebSocket

from app.config import Settings

ADMIN_COOKIE = "va_admin"
VISITOR_COOKIE = "va_visitor"
SESSION_TTL_S = 12 * 3600


def public_mode(settings: Settings) -> bool:
    return bool(settings.admin_password)


def _secret(settings: Settings) -> bytes:
    return (settings.session_secret or settings.admin_password or "").encode()


def sign(settings: Settings, payload: str) -> str:
    mac = hmac.new(_secret(settings), payload.encode(), hashlib.sha256).digest()
    return payload + "." + base64.urlsafe_b64encode(mac).decode().rstrip("=")


def verify(settings: Settings, token: str | None) -> str | None:
    if not token or "." not in token:
        return None
    payload, _ = token.rsplit(".", 1)
    return payload if hmac.compare_digest(sign(settings, payload), token) else None


def make_admin_token(settings: Settings) -> str:
    return sign(settings, f"admin:{int(time.time()) + SESSION_TTL_S}")


def is_admin(settings: Settings, cookies: dict[str, str]) -> bool:
    if not public_mode(settings):
        return True
    payload = verify(settings, cookies.get(ADMIN_COOKIE))
    if not payload or not payload.startswith("admin:"):
        return False
    return int(payload.split(":", 1)[1]) > time.time()


def require_admin(request: Request) -> None:
    """FastAPI dependency for HTTP routes."""
    if not is_admin(request.app.state.settings, request.cookies):
        raise HTTPException(401, "Admin login required")


def ws_is_admin(ws: WebSocket) -> bool:
    return is_admin(ws.app.state.settings, ws.cookies)


def client_ip(request: Request | WebSocket) -> str:
    h = request.headers
    return (h.get("cf-connecting-ip") or (h.get("x-forwarded-for") or "").split(",")[0].strip()
            or (request.client.host if request.client else "unknown"))


def visitor_id(settings: Settings, request: Request) -> tuple[str, str | None]:
    """(visitor id, new signed cookie value if one must be set)."""
    vid = verify(settings, request.cookies.get(VISITOR_COOKIE))
    if vid:
        return vid, None
    vid = secrets.token_hex(8)
    return vid, sign(settings, vid)


def visitor_phone(settings: Settings, vid: str) -> str:
    """A stable, private caller identity for a visitor (not a real number)."""
    digest = hmac.new(_secret(settings), vid.encode(), hashlib.sha256).hexdigest()
    return "+000" + str(int(digest[:12], 16))[:10].rjust(10, "0")


class Limiter:
    """In-memory sliding-window counters (one server process)."""

    def __init__(self) -> None:
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, limit: int, window_s: float) -> bool:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > window_s:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


class TTSBudget:
    """Characters sent to paid text-to-speech today (UTC). Resets at midnight or restart."""

    def __init__(self, daily_chars: int) -> None:
        self.daily_chars = daily_chars
        self.day = ""
        self.used = 0

    def _roll(self) -> None:
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.used = today, 0

    def available(self) -> bool:
        self._roll()
        return self.daily_chars <= 0 or self.used < self.daily_chars

    def spend(self, chars: int) -> None:
        self._roll()
        self.used += chars


def check_call_allowed(request: Request, ip_key: str) -> None:
    """Raise 429 if this visitor or the server is over its call limits (public mode only)."""
    app = request.app
    s: Settings = app.state.settings
    if not public_mode(s) or is_admin(s, request.cookies):
        return
    if app.state.registry.live_count() >= s.public_max_concurrent_calls:
        raise HTTPException(429, "The agent is busy with other callers right now. Please try again in a minute.")
    if not app.state.limiter.allow(f"call:{ip_key}", s.public_calls_per_hour, 3600):
        raise HTTPException(429, "You've reached the limit of test calls for this hour. Please try again later.")
