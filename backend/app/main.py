"""FastAPI entry point: `uvicorn app.main:app --reload` from the backend folder."""

from __future__ import annotations

import asyncio

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.security import Limiter, TTSBudget, public_mode, require_admin

from app.agent.brain import make_brain
from app.agent.orchestrator import SessionRegistry
from app.api import analytics, auth, calls, crm, voice
from app.config import Settings, get_settings
from app.db import session as db_session
from app.services.events import bus

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db_session.init_engine(settings.database_url)
        if settings.auto_create_tables:
            await db_session.create_all()
        async with db_session.session_factory()() as db:
            from app.services.store import get_active_rule_set

            await get_active_rule_set(db)
        Path(settings.storage_dir, "recordings").mkdir(parents=True, exist_ok=True)
        warm: list[asyncio.Task] = []
        if settings.elevenlabs_api_key and settings.tts_provider in ("auto", "elevenlabs") and not (
            settings.tts_provider == "auto" and settings.sarvam_api_key
        ):
            from app.voice.tts import warm_up_elevenlabs

            # The first use of a Voice Library voice adds it to the account (8-13 s); do it now,
            # not during a caller's first sentence.
            warm.append(asyncio.create_task(warm_up_elevenlabs(settings)))
        if app.state.brain.name == "ollama" or getattr(getattr(app.state.brain, "backup", None), "name", None) == "ollama":
            from app.agent.ollama_brain import warm_up_ollama

            warm.append(asyncio.create_task(warm_up_ollama(settings)))
        yield
        for task in warm:
            if not task.done():
                task.cancel()
        await db_session.get_engine().dispose()

    public = public_mode(settings)
    app = FastAPI(title="Multilingual AI Voice Agent", version="0.2.0", lifespan=lifespan,
                  docs_url=None if public else "/docs", redoc_url=None if public else "/redoc",
                  openapi_url=None if public else "/openapi.json")
    app.state.limiter = Limiter()
    app.state.tts_budget = TTSBudget(settings.tts_daily_char_budget) if public else None
    app.state.settings = settings
    app.state.brain = make_brain(settings)
    app.state.registry = SessionRegistry()
    app.state.bus = bus

    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
        allow_methods=["*"], allow_headers=["*"],
    )
    admin = [Depends(require_admin)]
    app.include_router(auth.router)
    app.include_router(calls.router)
    app.include_router(crm.customers, dependencies=admin)
    app.include_router(crm.leads, dependencies=admin)
    app.include_router(crm.rules, dependencies=admin)
    app.include_router(analytics.router, dependencies=admin)
    app.include_router(analytics.live)
    app.include_router(voice.router)

    @app.get("/health", tags=["health"])
    async def health() -> dict:
        return {
            "status": "ok",
            "brain": app.state.brain.name,
            "llm_model": (
                settings.llm_model
                if app.state.brain.name == "claude"
                else settings.ollama_model
                if app.state.brain.name == "ollama"
                else None
            ),
            "database": settings.database_url.split("://")[0],
            "stt": "deepgram" if settings.deepgram_api_key and settings.stt_provider in ("auto", "deepgram") else "browser",
            "tts": settings.tts_provider if settings.tts_provider != "auto" else (
                "sarvam" if settings.sarvam_api_key else "elevenlabs" if settings.elevenlabs_api_key else "browser"),
            "agent": {"name": settings.agent_name, "gender": settings.agent_gender, "company": settings.company_name},
            "twilio": bool(settings.twilio_account_sid and settings.twilio_auth_token and settings.twilio_phone_number),
        }

    return app


app = create_app()
