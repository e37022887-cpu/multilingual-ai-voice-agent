"""Minimal Twilio REST + webhook helpers (no SDK needed)."""

from __future__ import annotations

import base64
import hashlib
import hmac
from xml.sax.saxutils import quoteattr

import httpx

from app.config import Settings

API = "https://api.twilio.com/2010-04-01"


class TwilioError(Exception):
    pass


def twilio_configured(settings: Settings) -> bool:
    return bool(settings.twilio_account_sid and settings.twilio_auth_token and settings.twilio_phone_number)


def compute_signature(auth_token: str, url: str, params: dict[str, str]) -> str:
    """Twilio's X-Twilio-Signature: HMAC-SHA1 over the full URL plus sorted POST params."""
    data = url + "".join(k + params[k] for k in sorted(params))
    digest = hmac.new(auth_token.encode(), data.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def valid_signature(auth_token: str, url: str, params: dict[str, str], signature: str | None) -> bool:
    if not signature:
        return False
    return hmac.compare_digest(compute_signature(auth_token, url, params), signature)


def stream_twiml(ws_url: str, call_id: str) -> str:
    """Connect the call audio to our websocket; hang up when the stream ends."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response><Connect>"
        f"<Stream url={quoteattr(ws_url)}><Parameter name=\"call_id\" value={quoteattr(call_id)}/></Stream>"
        "</Connect><Hangup/></Response>"
    )


async def dial(settings: Settings, to: str, voice_url: str, status_url: str, client: httpx.AsyncClient | None = None) -> str:
    """Start an outbound call. Returns the Twilio CallSid."""
    if not twilio_configured(settings):
        raise TwilioError("Twilio is not configured (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER)")
    data = {
        "To": to,
        "From": settings.twilio_phone_number or "",
        "Url": voice_url,
        "Method": "POST",
        "StatusCallback": status_url,
        "StatusCallbackMethod": "POST",
        "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"],
        "Timeout": "30",
    }
    own = client is None
    client = client or httpx.AsyncClient(timeout=15)
    try:
        r = await client.post(
            f"{API}/Accounts/{settings.twilio_account_sid}/Calls.json",
            data=data, auth=(settings.twilio_account_sid or "", settings.twilio_auth_token or ""),
        )
    finally:
        if own:
            await client.aclose()
    if r.status_code >= 300:
        raise TwilioError(f"Twilio HTTP {r.status_code}: {r.text[:300]}")
    return r.json()["sid"]
