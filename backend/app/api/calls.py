"""Call endpoints, including the text-mode conversation API (no audio needed)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.agent.orchestrator import CallEndedError, TurnOutcome
from app.security import (
    VISITOR_COOKIE, check_call_allowed, client_ip, is_admin, public_mode, require_admin, visitor_id, visitor_phone,
)
from app.api.deps import get_app_settings, get_registry, load_session
from app.voice import twilio_client
from app.db.models import Call, FieldChange
from app.db.session import get_db
from app.schemas import (
    BargeInIn,
    CallCreate,
    CallCreated,
    CallDetail,
    CallListItem,
    EndCallIn,
    FieldChangeOut,
    OutboundCallCreate,
    Page,
    TurnIn,
    TurnOut,
)
from app.services.store import create_call

router = APIRouter(prefix="/api/calls", tags=["calls"])

END_REASONS = {"hangup": None, "dropped": "DROPPED", "no_answer": "NO_ANSWER", "agent": None}


def _ws_url(request: Request, call_id: str) -> str:
    scheme = "wss" if request.url.scheme == "https" else "ws"
    return f"{scheme}://{request.url.netloc}/ws/call/{call_id}"


async def _created(request: Request, call: Call, start: bool) -> CallCreated:
    greeting = None
    if start:
        session = await load_session(request, call.id)
        greeting = await session.start()
    return CallCreated(
        call_id=call.id, customer_id=call.customer_id, lead_id=call.lead_id,
        status="in_progress" if start else call.status, greeting=greeting, ws_url=_ws_url(request, call.id),
    )


@router.post("", response_model=CallCreated, status_code=201)
async def create(body: CallCreate, request: Request, response: Response, db: AsyncSession = Depends(get_db)) -> CallCreated:
    settings = request.app.state.settings
    phone, name = body.customer_phone, body.customer_name
    if public_mode(settings) and not is_admin(settings, request.cookies):
        # Visitors: browser calls only, under a private per-browser identity, within limits.
        if body.channel != "browser" or body.start:
            raise HTTPException(403, "Only browser test calls are open to the public")
        check_call_allowed(request, client_ip(request))
        vid, cookie = visitor_id(settings, request)
        if cookie:
            response.set_cookie(VISITOR_COOKIE, cookie, max_age=180 * 86400, httponly=True, samesite="lax",
                                secure=request.url.scheme == "https")
        phone, name = visitor_phone(settings, vid), None
    call = await create_call(
        db, direction=body.direction, channel=body.channel, phone=phone,
        name=name, language=body.language,
    )
    return await _created(request, call, body.start)


@router.post("/outbound", response_model=CallCreated, status_code=201, dependencies=[Depends(require_admin)])
async def create_outbound(body: OutboundCallCreate, request: Request, db: AsyncSession = Depends(get_db)) -> CallCreated:
    """Queue an outbound call. With channel=text/browser it starts straight away (simulated
    pickup); Twilio dialing is added with the voice pipeline in Step 3."""
    call = await create_call(
        db, direction="outbound", channel=body.channel, phone=body.customer_phone,
        name=body.customer_name, language=body.language,
    )
    if body.channel == "twilio":
        settings = get_app_settings(request)
        base = (settings.public_base_url or f"{request.url.scheme}://{request.url.netloc}").rstrip("/")
        try:
            sid = await twilio_client.dial(
                settings, body.customer_phone,
                voice_url=f"{base}/api/twilio/voice?call_id={call.id}",
                status_url=f"{base}/api/twilio/status?call_id={call.id}",
            )
        except twilio_client.TwilioError as e:
            call.status, call.failure_reason = "failed", "NO_ANSWER"
            call.metadata_ = {**(call.metadata_ or {}), "dial_error": str(e)[:300]}
            await db.commit()
            raise HTTPException(502, f"could not place the call: {e}") from None
        call.status = "ringing"
        call.metadata_ = {**(call.metadata_ or {}), "twilio_call_sid": sid}
        await db.commit()
    # text calls start now; browser calls start when the page connects to ws_url
    return await _created(request, call, start=body.channel == "text")


@router.post("/{call_id}/start", response_model=CallCreated, dependencies=[Depends(require_admin)])
async def start(call_id: str, request: Request, db: AsyncSession = Depends(get_db)) -> CallCreated:
    call = await db.get(Call, call_id)
    if call is None:
        raise HTTPException(404, "call not found")
    if call.status != "queued":
        raise HTTPException(409, f"call is {call.status}")
    return await _created(request, call, start=True)


def _turn_out(o: TurnOutcome) -> TurnOut:
    return TurnOut(**o.__dict__)


@router.post("/{call_id}/turns", response_model=TurnOut, dependencies=[Depends(require_admin)])
async def customer_turn(call_id: str, body: TurnIn, request: Request) -> TurnOut:
    """Send what the customer said (text mode). Returns the agent's reply and the updated record."""
    session = await load_session(request, call_id)
    if session.started_at is None:
        raise HTTPException(409, "call not started: POST /api/calls/{id}/start first")
    try:
        outcome = await session.handle_customer_text(body.text, language=body.language, confidence=body.confidence)
    except CallEndedError:
        raise HTTPException(409, "call has already ended") from None
    if outcome.ended:
        get_registry(request).discard(call_id)
    return _turn_out(outcome)


@router.post("/{call_id}/silence", response_model=TurnOut, dependencies=[Depends(require_admin)])
async def silence(call_id: str, request: Request) -> TurnOut:
    """Simulate a silence timeout (the voice pipeline calls this itself after N seconds)."""
    session = await load_session(request, call_id)
    try:
        outcome = await session.handle_silence()
    except CallEndedError:
        raise HTTPException(409, "call has already ended") from None
    if outcome.ended:
        get_registry(request).discard(call_id)
    return _turn_out(outcome)


@router.post("/{call_id}/barge-in", status_code=204, dependencies=[Depends(require_admin)])
async def barge_in(call_id: str, body: BargeInIn, request: Request) -> None:
    """Simulate the customer interrupting: only `heard_text` of the last reply was heard."""
    session = await load_session(request, call_id)
    await session.handle_barge_in(body.heard_text)


@router.post("/{call_id}/end", dependencies=[Depends(require_admin)])
async def end(call_id: str, body: EndCallIn, request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    registry = get_registry(request)
    session = registry.get(call_id)
    if session is None:
        call = await db.get(Call, call_id)
        if call is None:
            raise HTTPException(404, "call not found")
        if call.status in ("completed", "failed", "dropped"):
            raise HTTPException(409, "call has already ended")
        session = await load_session(request, call_id)
    result = await session.end(failure_reason=END_REASONS[body.reason])
    if session.post_call_task:
        await session.post_call_task  # include the summary in the response
    registry.discard(call_id)
    call = await db.get(Call, call_id, populate_existing=True)
    return {**result, "summary": call.summary if call else None}


@router.get("", response_model=Page[CallListItem], dependencies=[Depends(require_admin)])
async def list_calls(
    db: AsyncSession = Depends(get_db),
    status: str | None = None,
    outcome: str | None = None,
    failure_reason: str | None = None,
    direction: str | None = None,
    language: str | None = None,
    customer_id: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Page[CallListItem]:
    q = select(Call)
    for col, val in ((Call.status, status), (Call.outcome, outcome), (Call.failure_reason, failure_reason),
                     (Call.direction, direction), (Call.customer_id, customer_id)):
        if val:
            q = q.where(col == val)
    if since:
        q = q.where(Call.created_at >= since)
    if until:
        q = q.where(Call.created_at <= until)
    calls = (await db.execute(q.options(selectinload(Call.customer), selectinload(Call.lead))
                              .order_by(Call.created_at.desc()))).scalars().all()
    if language:
        calls = [c for c in calls if language in (c.languages_used or [])]
    total = len(calls)
    items = []
    for c in calls[offset : offset + limit]:
        item = CallListItem.model_validate(c)
        item.customer_name = c.customer.name if c.customer else None
        item.customer_phone = c.customer.phone if c.customer else None
        item.lead_tier = c.lead.tier if c.lead else None
        item.lead_score = c.lead.score if c.lead else None
        items.append(item)
    return Page[CallListItem](items=items, total=total, limit=limit, offset=offset)


@router.get("/{call_id}", response_model=CallDetail, dependencies=[Depends(require_admin)])
async def get_call(call_id: str, db: AsyncSession = Depends(get_db)) -> CallDetail:
    call = (
        await db.execute(
            select(Call).where(Call.id == call_id).options(
                selectinload(Call.customer), selectinload(Call.lead), selectinload(Call.turns), selectinload(Call.events)
            )
        )
    ).scalars().first()
    if call is None:
        raise HTTPException(404, "call not found")
    detail = CallDetail.model_validate(call)
    changes = (
        await db.execute(select(FieldChange).where(FieldChange.call_id == call_id).order_by(FieldChange.created_at))
    ).scalars().all()
    detail.field_changes = [FieldChangeOut.model_validate(c) for c in changes]
    return detail


@router.get("/{call_id}/recording", dependencies=[Depends(require_admin)])
async def recording(call_id: str, request: Request, db: AsyncSession = Depends(get_db)) -> FileResponse:
    call = await db.get(Call, call_id)
    if call is None:
        raise HTTPException(404, "call not found")
    if not call.recording_path:
        raise HTTPException(404, "no recording for this call")
    path = Path(call.recording_path)
    if not path.is_absolute():
        path = Path(get_app_settings(request).storage_dir) / path
    storage = Path(get_app_settings(request).storage_dir).resolve()
    resolved = path.resolve()
    if not resolved.is_relative_to(storage) or not resolved.exists():
        raise HTTPException(404, "recording file missing")
    return FileResponse(resolved, media_type="audio/wav", filename=f"{call_id}.wav")


@router.get("/stats/active", dependencies=[Depends(require_admin)])
async def active_calls(db: AsyncSession = Depends(get_db)) -> dict:
    n = await db.scalar(select(func.count(Call.id)).where(Call.status == "in_progress"))
    return {"in_progress": n or 0}

