from __future__ import annotations

from fastapi import HTTPException, Request

from app.agent.brain import Brain
from app.agent.orchestrator import CallEndedError, CallSession, SessionRegistry
from app.config import Settings
from app.services.events import EventBus


def get_brain(request: Request) -> Brain:
    return request.app.state.brain


def get_registry(request: Request) -> SessionRegistry:
    return request.app.state.registry


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_bus(request: Request) -> EventBus:
    return request.app.state.bus


async def load_session(request: Request, call_id: str) -> CallSession:
    registry = get_registry(request)
    try:
        return await registry.get_or_load(call_id, get_brain(request), get_app_settings(request), get_bus(request))
    except KeyError:
        raise HTTPException(404, "call not found") from None
    except CallEndedError:
        raise HTTPException(409, "call has already ended") from None
