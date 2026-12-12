"""Dashboard KPIs and the live event feed."""

from __future__ import annotations

import asyncio
import contextlib
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Call, Lead
from app.db.session import get_db
from app.security import ws_is_admin
from app.services.store import as_aware

router = APIRouter(prefix="/api/analytics", tags=["analytics"])
live = APIRouter(tags=["live"])


@router.get("/overview")
async def overview(db: AsyncSession = Depends(get_db), days: int = Query(30, ge=1, le=365)) -> dict:
    since = datetime.now(UTC) - timedelta(days=days)
    calls = (await db.execute(select(Call).where(Call.created_at >= since))).scalars().all()
    leads = (await db.execute(select(Lead))).scalars().all()
    finished = [c for c in calls if c.status in ("completed", "failed", "dropped")]
    durations = [c.duration_s for c in finished if c.duration_s is not None]
    latencies = [c.avg_response_latency_ms for c in finished if c.avg_response_latency_ms]
    qualified = sum(1 for c in finished if c.outcome == "qualified")
    languages: Counter[str] = Counter()
    for c in calls:
        languages.update(c.languages_used or [])
    return {
        "window_days": days,
        "total_calls": len(calls),
        "in_progress": sum(1 for c in calls if c.status == "in_progress"),
        "completed": sum(1 for c in calls if c.status == "completed"),
        "failed": sum(1 for c in calls if c.status in ("failed", "dropped")),
        "qualification_rate": round(qualified / len(finished), 3) if finished else 0.0,
        "avg_duration_s": round(sum(durations) / len(durations), 1) if durations else 0.0,
        "avg_response_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
        "outcomes": dict(Counter(c.outcome for c in finished if c.outcome)),
        "failure_reasons": dict(Counter(c.failure_reason for c in finished if c.failure_reason)),
        "languages": dict(languages),
        "calls_with_language_switch": sum(1 for c in calls if (c.language_switches or 0) > 0),
        "total_interruptions": sum(c.interruptions or 0 for c in calls),
        "lead_tiers": dict(Counter(lead.tier for lead in leads if lead.tier)),
        "direction": dict(Counter(c.direction for c in calls)),
    }


@router.get("/timeseries")
async def timeseries(db: AsyncSession = Depends(get_db), days: int = Query(14, ge=1, le=365)) -> list[dict]:
    """Calls per day, split by outcome (failed calls by failure reason)."""
    start = (datetime.now(UTC) - timedelta(days=days - 1)).date()
    calls = (await db.execute(select(Call).where(Call.created_at >= datetime.combine(start, datetime.min.time(), UTC)))).scalars().all()
    buckets: dict[str, Counter[str]] = defaultdict(Counter)
    for c in calls:
        day = as_aware(c.created_at).date().isoformat()  # type: ignore[union-attr]
        key = c.outcome or (f"failed:{c.failure_reason}" if c.failure_reason else c.status)
        buckets[day][key] += 1
        buckets[day]["total"] += 1
    return [
        {"date": (start + timedelta(days=i)).isoformat(), **buckets.get((start + timedelta(days=i)).isoformat(), Counter())}
        for i in range(days)
    ]


@live.websocket("/ws/live")
async def live_feed(ws: WebSocket) -> None:
    """Pushes call_started / transcript / lead_update / call_event / call_ended / call_summary."""
    await ws.accept()
    if not ws_is_admin(ws):
        await ws.close(code=4401)
        return
    bus = ws.app.state.bus
    async with bus.subscribe() as queue:
        receiver = asyncio.create_task(ws.receive_text())  # detects the client closing
        try:
            while True:
                getter = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({getter, receiver}, return_when=asyncio.FIRST_COMPLETED)
                if receiver in done:
                    getter.cancel()
                    break
                await ws.send_json(getter.result())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            receiver.cancel()
            with contextlib.suppress(Exception):
                await ws.close()
