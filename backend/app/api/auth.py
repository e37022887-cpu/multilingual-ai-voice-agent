"""Admin login for public deployments (see app/security.py)."""

from __future__ import annotations

import hmac

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from app.security import ADMIN_COOKIE, SESSION_TTL_S, client_ip, is_admin, make_admin_token, public_mode

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    password: str


@router.get("/me")
async def me(request: Request) -> dict:
    s = request.app.state.settings
    return {"admin": is_admin(s, request.cookies), "login_required": public_mode(s)}


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response) -> dict:
    s = request.app.state.settings
    if not public_mode(s):
        return {"admin": True}
    if not request.app.state.limiter.allow(f"login:{client_ip(request)}", 5, 300):
        raise HTTPException(429, "Too many attempts. Wait a few minutes and try again.")
    if not hmac.compare_digest(body.password.encode(), (s.admin_password or "").encode()):
        raise HTTPException(401, "Wrong password")
    response.set_cookie(ADMIN_COOKIE, make_admin_token(s), max_age=SESSION_TTL_S, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")
    return {"admin": True}


@router.post("/logout")
async def logout(response: Response) -> dict:
    response.delete_cookie(ADMIN_COOKIE)
    return {"admin": False}
