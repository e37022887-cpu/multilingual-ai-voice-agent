"""Small database helpers shared by the API and the orchestrator."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Call, Customer, Lead, QualificationRuleSet
from app.qualification.engine import load_default_rules


def as_aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes even for timezone=True columns; they are stored as UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


async def get_active_rule_set(db: AsyncSession) -> QualificationRuleSet:
    """The active rule set, seeding the default one on first use."""
    rs = (await db.execute(select(QualificationRuleSet).where(QualificationRuleSet.is_active.is_(True)))).scalars().first()
    if rs:
        return rs
    defaults = load_default_rules()
    rs = (
        await db.execute(
            select(QualificationRuleSet).where(
                QualificationRuleSet.name == defaults["name"], QualificationRuleSet.version == defaults["version"]
            )
        )
    ).scalars().first()
    if rs is None:
        rs = QualificationRuleSet(name=defaults["name"], version=defaults["version"], rules=defaults)
        db.add(rs)
    rs.is_active = True
    await db.commit()
    await db.refresh(rs)
    return rs


async def find_or_create_customer(
    db: AsyncSession, phone: str | None, name: str | None = None, language: str | None = None
) -> Customer:
    customer = None
    if phone:
        customer = (await db.execute(select(Customer).where(Customer.phone == phone))).scalars().first()
    if customer is None:
        customer = Customer(phone=phone or None, name=name, preferred_language=language)
        db.add(customer)
        await db.flush()
    else:
        if name and not customer.name:
            customer.name = name
    return customer


async def latest_open_lead(db: AsyncSession, customer: Customer) -> Lead:
    """Customers keep one lead that carries across calls (long-term memory of the requirement)."""
    lead = (
        await db.execute(
            select(Lead).where(Lead.customer_id == customer.id).order_by(Lead.updated_at.desc()).limit(1)
        )
    ).scalars().first()
    if lead is None:
        lead = Lead(customer_id=customer.id)
        db.add(lead)
        await db.flush()
    return lead


async def create_call(
    db: AsyncSession,
    *,
    direction: str = "inbound",
    channel: str = "browser",
    phone: str | None = None,
    name: str | None = None,
    language: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> Call:
    customer = await find_or_create_customer(db, phone, name, language)
    lead = await latest_open_lead(db, customer)
    call = Call(
        customer_id=customer.id,
        lead_id=lead.id,
        direction=direction,
        channel=channel,
        status="queued",
        metadata_=metadata or {},
    )
    db.add(call)
    await db.commit()
    await db.refresh(call)
    return call
