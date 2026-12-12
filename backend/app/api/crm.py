"""Customers, leads and qualification rule sets."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.agent.clarification import LeadState
from app.db.models import Customer, FieldChange, Lead, QualificationRuleSet
from app.db.session import get_db
from app.qualification.engine import evaluate, validate_rules
from app.schemas import (
    CustomerDetail,
    CustomerIn,
    CustomerOut,
    CustomerPatch,
    LeadDetail,
    LeadPatch,
    LeadWithCustomer,
    Page,
    RuleSetIn,
    RuleSetOut,
    RuleValidateIn,
)
from app.services.store import as_aware, get_active_rule_set

customers = APIRouter(prefix="/api/customers", tags=["customers"])
leads = APIRouter(prefix="/api/leads", tags=["leads"])
rules = APIRouter(prefix="/api/rules", tags=["rules"])


# --- Customers ------------------------------------------------------------------------------


@customers.get("", response_model=Page[CustomerOut])
async def list_customers(
    db: AsyncSession = Depends(get_db), q: str | None = None,
    limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
) -> Page[CustomerOut]:
    stmt = select(Customer)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Customer.name.ilike(like) | Customer.phone.ilike(like))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (await db.execute(stmt.order_by(Customer.updated_at.desc()).limit(limit).offset(offset))).scalars().all()
    return Page[CustomerOut](items=[CustomerOut.model_validate(r) for r in rows], total=total, limit=limit, offset=offset)


@customers.post("", response_model=CustomerOut, status_code=201)
async def create_customer(body: CustomerIn, db: AsyncSession = Depends(get_db)) -> Customer:
    customer = Customer(**body.model_dump())
    db.add(customer)
    try:
        await db.commit()
    except IntegrityError:
        raise HTTPException(409, "a customer with this phone already exists") from None
    await db.refresh(customer)
    return customer


@customers.get("/{customer_id}", response_model=CustomerDetail)
async def get_customer(customer_id: str, db: AsyncSession = Depends(get_db)) -> Customer:
    customer = (
        await db.execute(
            select(Customer).where(Customer.id == customer_id)
            .options(selectinload(Customer.memories), selectinload(Customer.leads))
        )
    ).scalars().first()
    if customer is None:
        raise HTTPException(404, "customer not found")
    return customer


@customers.patch("/{customer_id}", response_model=CustomerOut)
async def patch_customer(customer_id: str, body: CustomerPatch, db: AsyncSession = Depends(get_db)) -> Customer:
    customer = await db.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(404, "customer not found")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(customer, k, v)
    await db.commit()
    await db.refresh(customer)
    return customer


# --- Leads --------------------------------------------------------------------------------------


async def _rescore(db: AsyncSession, lead: Lead) -> None:
    rs = await get_active_rule_set(db)
    customer = await db.get(Customer, lead.customer_id)
    state = LeadState.from_lead(lead, customer)
    result = evaluate(state.facts(), rs.rules)
    lead.score, lead.tier, lead.qualification_status = result.score, result.tier, result.status
    lead.qualification_details = result.to_dict()
    lead.rule_set_id = rs.id


@leads.get("", response_model=Page[LeadWithCustomer])
async def list_leads(
    db: AsyncSession = Depends(get_db), tier: str | None = None, status: str | None = None,
    limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
) -> Page[LeadWithCustomer]:
    stmt = select(Lead)
    if tier:
        stmt = stmt.where(Lead.tier == tier)
    if status:
        stmt = stmt.where(Lead.qualification_status == status)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        await db.execute(stmt.options(selectinload(Lead.customer)).order_by(Lead.updated_at.desc()).limit(limit).offset(offset))
    ).scalars().all()
    return Page[LeadWithCustomer](items=[LeadWithCustomer.model_validate(r) for r in rows], total=total, limit=limit, offset=offset)


@leads.get("/{lead_id}", response_model=LeadDetail)
async def get_lead(lead_id: str, db: AsyncSession = Depends(get_db)) -> Lead:
    lead = (
        await db.execute(
            select(Lead).where(Lead.id == lead_id).options(selectinload(Lead.customer), selectinload(Lead.field_changes))
        )
    ).scalars().first()
    if lead is None:
        raise HTTPException(404, "lead not found")
    return lead


@leads.patch("/{lead_id}", response_model=LeadDetail)
async def patch_lead(lead_id: str, body: LeadPatch, db: AsyncSession = Depends(get_db)) -> Lead:
    """Manual edits from the dashboard; each one is logged as a 'manual' field change."""
    lead = await db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(404, "lead not found")
    for k, v in body.model_dump(exclude_unset=True).items():
        old = getattr(lead, k)
        if k == "preferred_callback_time":
            old = as_aware(old)
        if old != v:
            db.add(FieldChange(lead_id=lead.id, field=k, old_value=None if old is None else str(old),
                               new_value=None if v is None else str(v), change_type="manual"))
            setattr(lead, k, v)
            if k in (lead.unconfirmed_fields or []):
                lead.unconfirmed_fields = [f for f in lead.unconfirmed_fields if f != k]
    await _rescore(db, lead)
    await db.commit()
    return await get_lead(lead_id, db)


@leads.post("/{lead_id}/rescore", response_model=LeadDetail)
async def rescore(lead_id: str, db: AsyncSession = Depends(get_db)) -> Lead:
    lead = await db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(404, "lead not found")
    await _rescore(db, lead)
    await db.commit()
    return await get_lead(lead_id, db)


# --- Rules ------------------------------------------------------------------------------------------


@rules.get("", response_model=list[RuleSetOut])
async def list_rule_sets(db: AsyncSession = Depends(get_db)) -> list[QualificationRuleSet]:
    await get_active_rule_set(db)  # make sure the default exists
    return list((await db.execute(select(QualificationRuleSet).order_by(QualificationRuleSet.created_at.desc()))).scalars().all())


@rules.get("/active", response_model=RuleSetOut)
async def active_rule_set(db: AsyncSession = Depends(get_db)) -> QualificationRuleSet:
    return await get_active_rule_set(db)


async def _activate(db: AsyncSession, rs: QualificationRuleSet) -> None:
    await db.execute(update(QualificationRuleSet).values(is_active=False))
    rs.is_active = True


@rules.post("", response_model=RuleSetOut, status_code=201)
async def create_rule_set(body: RuleSetIn, db: AsyncSession = Depends(get_db)) -> QualificationRuleSet:
    """Create a new version. Versions are immutable so past scores stay explainable."""
    errors = validate_rules(body.rules)
    if errors:
        raise HTTPException(422, {"errors": errors})
    name = body.rules["name"]
    latest = await db.scalar(select(func.max(QualificationRuleSet.version)).where(QualificationRuleSet.name == name)) or 0
    version = latest + 1
    rs = QualificationRuleSet(name=name, version=version, rules={**body.rules, "version": version})
    db.add(rs)
    await db.flush()
    if body.activate:
        await _activate(db, rs)
    await db.commit()
    await db.refresh(rs)
    return rs


@rules.post("/{rule_set_id}/activate", response_model=RuleSetOut)
async def activate(rule_set_id: str, db: AsyncSession = Depends(get_db)) -> QualificationRuleSet:
    rs = await db.get(QualificationRuleSet, rule_set_id)
    if rs is None:
        raise HTTPException(404, "rule set not found")
    await _activate(db, rs)
    await db.commit()
    await db.refresh(rs)
    return rs


@rules.post("/validate")
async def validate(body: RuleValidateIn) -> dict[str, Any]:
    """Dry run: check a rule set and score a sample lead with it."""
    errors = validate_rules(body.rules)
    result = None
    if not errors and body.sample_lead is not None:
        result = evaluate(body.sample_lead, body.rules).to_dict()
    return {"valid": not errors, "errors": errors, "result": result}
