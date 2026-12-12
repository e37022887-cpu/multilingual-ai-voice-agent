"""Applies each turn's field updates to the lead, deterministically.

This is where the advanced challenge is enforced:
- initial / update / correction values are applied and logged (old -> new);
- a contradiction keeps the OLD value and opens a pending clarification;
- the next value given for a pending field resolves it;
- a clarification the customer dodges too often is settled with the latest value and flagged
  as unconfirmed for a human to check.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo
from typing import Any

from dateutil import parser as dateparser

from app.agent.brain import FieldUpdate
from app.agent.timefmt import callback_problem, written_when
from app.agent.extraction import (
    format_budget,
    parse_budget,
    parse_callback_time,
    parse_interest,
    parse_timeline_months,
)

# Field name used by the LLM -> attributes on LeadState that it sets.
FIELD_ATTRS: dict[str, tuple[str, ...]] = {
    "name": ("name",),
    "requirement": ("requirement",),
    "location": ("location",),
    "budget": ("budget_min", "budget_max", "budget_raw"),
    "interest_level": ("interest_level",),
    "preferred_callback_time": ("preferred_callback_time", "callback_raw"),
    "timeline": ("timeline_months",),
}


@dataclass
class LeadState:
    name: str | None = None
    requirement: str | None = None
    location: str | None = None
    budget_min: int | None = None
    budget_max: int | None = None
    budget_raw: str | None = None
    interest_level: str | None = None
    preferred_callback_time: datetime | None = None
    callback_raw: str | None = None
    timeline_months: int | None = None
    unconfirmed_fields: list[str] = field(default_factory=list)

    @classmethod
    def from_lead(cls, lead: Any, customer: Any | None = None, tz: str | None = None) -> LeadState:
        """The name lives on the customer; everything else on the lead. Times come back from
        the database in UTC; `tz` converts the callback time to the caller's clock."""
        kw = {k: getattr(lead, k) for k in cls.__dataclass_fields__ if k not in ("name", "unconfirmed_fields")}
        cb = kw.get("preferred_callback_time")
        if cb is not None and tz:
            if cb.tzinfo is None:
                cb = cb.replace(tzinfo=UTC)
            kw["preferred_callback_time"] = cb.astimezone(ZoneInfo(tz))
        return cls(
            **kw,
            name=getattr(customer, "name", None),
            unconfirmed_fields=list(lead.unconfirmed_fields or []),
        )

    def apply_to(self, lead: Any, customer: Any | None = None) -> None:
        for k, v in asdict(self).items():
            if k == "name":
                if customer is not None and v:
                    customer.name = v
            else:
                setattr(lead, k, v)

    def display(self, fld: str) -> str | None:
        if fld == "budget":
            return format_budget(self.budget_min, self.budget_max) or self.budget_raw
        if fld == "preferred_callback_time":
            if self.preferred_callback_time:
                return written_when(self.preferred_callback_time)
            return self.callback_raw
        if fld == "timeline":
            if not self.timeline_months:
                return None
            return f"{self.timeline_months} month{'' if self.timeline_months == 1 else 's'}"
        return getattr(self, FIELD_ATTRS[fld][0])

    def is_known(self, fld: str) -> bool:
        if fld == "budget":
            return self.budget_min is not None or self.budget_max is not None
        if fld == "preferred_callback_time":
            return self.preferred_callback_time is not None or bool(self.callback_raw)
        return getattr(self, FIELD_ATTRS[fld][0]) not in (None, "")

    def record(self) -> dict[str, Any]:
        """What the agent sees in <call_state>."""
        return {
            "name": self.name,
            "requirement": self.requirement,
            "location": self.location,
            "budget": self.display("budget"),
            "timeline": self.display("timeline"),
            "interest_level": self.interest_level,
            "preferred_callback_time": self.preferred_callback_time.isoformat()
            if self.preferred_callback_time
            else self.callback_raw,
            "unconfirmed_fields": self.unconfirmed_fields,
        }

    def facts(self, intent: str | None = None) -> dict[str, Any]:
        """Input for the qualification engine."""
        return {
            "name": self.name,
            "requirement": self.requirement,
            "location": self.location,
            "budget": None
            if self.budget_min is None and self.budget_max is None
            else {"min": self.budget_min, "max": self.budget_max if self.budget_max is not None else self.budget_min},
            "interest_level": self.interest_level,
            "preferred_callback_time": self.preferred_callback_time.isoformat()
            if self.preferred_callback_time
            else self.callback_raw,
            "timeline_months": self.timeline_months,
            "intent": intent,
        }


@dataclass
class Pending:
    field: str
    previous: str | None
    new: str | None
    new_values: dict[str, Any]
    asks: int = 1

    def public(self) -> dict[str, Any]:
        return {"field": self.field, "previous": self.previous, "new": self.new, "times_asked": self.asks}


@dataclass
class AppliedChange:
    field: str
    old: str | None
    new: str | None
    change_type: str  # initial | update | correction | contradiction | unconfirmed
    resolved: bool = True


def normalize(update: FieldUpdate, now: datetime, tz: str, hours: tuple[int, int] = (0, 24)) -> dict[str, Any] | None:
    """Turn an LLM field update into LeadState attribute values. None = nothing usable."""
    fld, value = update.field, (update.value or "").strip()
    if fld not in FIELD_ATTRS:
        return None
    if fld == "budget":
        bmin = update.budget_min_inr or None
        bmax = update.budget_max_inr or None
        if bmin is None and bmax is None:
            bmin, bmax = parse_budget(value)
        if bmin is None and bmax is None:
            return None
        return {"budget_min": bmin, "budget_max": bmax, "budget_raw": value or None}
    if fld == "preferred_callback_time":
        when = None
        if update.callback_time_iso:
            try:
                when = dateparser.isoparse(update.callback_time_iso)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=ZoneInfo(tz))
            except (ValueError, OverflowError):
                when = None
        if when is None:
            when = parse_callback_time(value, now, tz)
        if when is None and not value:
            return None
        if when is not None and callback_problem(when, now.astimezone(ZoneInfo(tz)), *hours):
            return None  # in the past or outside calling hours: the agent asks again
        return {"preferred_callback_time": when, "callback_raw": value or None}
    if fld == "timeline":
        months = update.timeline_months or parse_timeline_months(value)
        return {"timeline_months": months} if months else None
    if fld == "interest_level":
        level = value.lower() if value.lower() in {"high", "medium", "low"} else parse_interest(value)
        return {"interest_level": level} if level else None
    return {FIELD_ATTRS[fld][0]: value} if value else None


def _display_of(fld: str, values: dict[str, Any]) -> str | None:
    tmp = LeadState(**{k: v for k, v in values.items()})
    return tmp.display(fld)


def _same(state: LeadState, fld: str, values: dict[str, Any]) -> bool:
    if fld == "budget":
        return (state.budget_min, state.budget_max) == (values["budget_min"], values["budget_max"])
    if fld == "preferred_callback_time":
        return state.preferred_callback_time == values["preferred_callback_time"] and (
            values["preferred_callback_time"] is not None or state.callback_raw == values["callback_raw"]
        )
    key = FIELD_ATTRS[fld][0]
    old = getattr(state, key)
    new = values[key]
    if isinstance(old, str) and isinstance(new, str):
        return old.strip().lower() == new.strip().lower()
    return old == new


def _set(state: LeadState, values: dict[str, Any]) -> None:
    for k, v in values.items():
        setattr(state, k, v)


def apply_updates(
    state: LeadState,
    pending: dict[str, Pending],
    updates: list[FieldUpdate],
    *,
    now: datetime,
    tz: str,
    max_asks: int = 2,
    hours: tuple[int, int] = (0, 24),
) -> list[AppliedChange]:
    """Mutates `state` and `pending`; returns the changes to log in field_changes."""
    changes: list[AppliedChange] = []
    touched: set[str] = set()

    for upd in updates:
        values = normalize(upd, now, tz, hours)
        if values is None:
            continue
        fld = upd.field
        touched.add(fld)
        old_display = state.display(fld)
        new_display = _display_of(fld, values)

        if fld in pending:
            # Any value given while we're asking about this field settles it.
            _set(state, values)
            if fld in state.unconfirmed_fields:
                state.unconfirmed_fields.remove(fld)
            pending.pop(fld)
            changes.append(AppliedChange(fld, old_display, new_display, "correction", True))
            continue

        if not state.is_known(fld):
            _set(state, values)
            changes.append(AppliedChange(fld, None, new_display, "initial"))
            continue

        if _same(state, fld, values):
            continue

        ctype = upd.change_type
        if fld in ("name", "interest_level"):
            # Names get corrected, interest naturally moves during a call: never a contradiction.
            ctype = "correction" if fld == "name" else "update"
        if ctype == "contradiction":
            pending[fld] = Pending(fld, old_display, new_display, values)
            changes.append(AppliedChange(fld, old_display, new_display, "contradiction", resolved=False))
            continue

        _set(state, values)
        if fld in state.unconfirmed_fields:
            state.unconfirmed_fields.remove(fld)
        changes.append(AppliedChange(fld, old_display, new_display, "correction" if ctype == "correction" else "update"))

    # Age clarifications the customer didn't address this turn.
    for fld in list(pending):
        if fld in touched:
            continue
        p = pending[fld]
        p.asks += 1
        if p.asks > max_asks:
            old_display = state.display(fld)
            _set(state, p.new_values)
            if fld not in state.unconfirmed_fields:
                state.unconfirmed_fields.append(fld)
            pending.pop(fld)
            changes.append(AppliedChange(fld, old_display, p.new, "unconfirmed", resolved=False))
    return changes
