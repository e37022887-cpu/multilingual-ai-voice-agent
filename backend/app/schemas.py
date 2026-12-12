"""Pydantic request/response models for the REST API."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

# SQLite drops tzinfo; values are stored in UTC, so label them as such on the way out.
AwareDT = Annotated[datetime, AfterValidator(lambda d: d if d.tzinfo else d.replace(tzinfo=UTC))]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Customers ------------------------------------------------------------------------------


class CustomerIn(BaseModel):
    phone: str | None = None
    name: str | None = None
    email: str | None = None
    preferred_language: Literal["en", "hi", "hinglish"] | None = None


class CustomerPatch(BaseModel):
    name: str | None = None
    email: str | None = None
    preferred_language: Literal["en", "hi", "hinglish"] | None = None


class MemoryOut(ORM):
    id: str
    kind: str
    content: str
    source_call_id: str | None
    created_at: AwareDT


class CustomerOut(ORM):
    id: str
    phone: str | None
    name: str | None
    email: str | None
    preferred_language: str | None
    created_at: AwareDT
    updated_at: AwareDT


# --- Leads ------------------------------------------------------------------------------------


class FieldChangeOut(ORM):
    id: str
    call_id: str | None
    turn_seq: int | None
    field: str
    old_value: str | None
    new_value: str | None
    change_type: str
    resolved: bool
    created_at: AwareDT


class LeadOut(ORM):
    id: str
    customer_id: str
    requirement: str | None
    location: str | None
    budget_min: int | None
    budget_max: int | None
    budget_currency: str
    budget_raw: str | None
    interest_level: str | None
    preferred_callback_time: AwareDT | None
    callback_raw: str | None
    timeline_months: int | None
    score: int
    tier: str | None
    qualification_status: str
    qualification_details: dict[str, Any]
    unconfirmed_fields: list[Any]
    rule_set_id: str | None
    created_at: AwareDT
    updated_at: AwareDT


class LeadWithCustomer(LeadOut):
    customer: CustomerOut | None = None


class LeadDetail(LeadWithCustomer):
    field_changes: list[FieldChangeOut] = []


class LeadPatch(BaseModel):
    requirement: str | None = None
    location: str | None = None
    budget_min: int | None = None
    budget_max: int | None = None
    interest_level: Literal["high", "medium", "low"] | None = None
    preferred_callback_time: AwareDT | None = None
    timeline_months: int | None = None


class CustomerDetail(CustomerOut):
    memories: list[MemoryOut] = []
    leads: list[LeadOut] = []


# --- Calls --------------------------------------------------------------------------------------


class CallCreate(BaseModel):
    direction: Literal["inbound", "outbound"] = "inbound"
    channel: Literal["browser", "twilio", "text"] = "text"
    customer_phone: str | None = None
    customer_name: str | None = None
    language: Literal["en", "hi", "hinglish"] | None = None
    start: bool = Field(True, description="Start the call immediately and return the greeting")


class OutboundCallCreate(BaseModel):
    customer_phone: str
    customer_name: str | None = None
    language: Literal["en", "hi", "hinglish"] | None = None
    channel: Literal["browser", "twilio", "text"] = "text"


class CallCreated(BaseModel):
    call_id: str
    customer_id: str | None
    lead_id: str | None
    status: str
    greeting: str | None = None
    ws_url: str


class TurnIn(BaseModel):
    text: str
    language: Literal["en", "hi", "hinglish"] | None = None
    confidence: float | None = Field(None, ge=0, le=1)


class BargeInIn(BaseModel):
    heard_text: str = ""


class EndCallIn(BaseModel):
    reason: Literal["hangup", "dropped", "no_answer", "agent"] = "hangup"


class TurnOut(BaseModel):
    reply: str
    language: str
    intent: str | None = None
    next_action: str
    ended: bool
    status: str | None = None
    outcome: str | None = None
    failure_reason: str | None = None
    field_changes: list[dict[str, Any]] = []
    lead: dict[str, Any] = {}
    qualification: dict[str, Any] = {}
    pending_clarifications: list[dict[str, Any]] = []
    off_topic: bool = False
    language_switched: bool = False
    latency_ms: int | None = None
    filler: str | None = None


class TurnRecord(ORM):
    id: str
    seq: int
    speaker: str
    text: str
    text_romanized: str | None
    language: str | None
    stt_confidence: float | None
    start_ms: int | None
    end_ms: int | None
    interrupted: bool
    intent: str | None
    latency_ms: int | None
    created_at: AwareDT


class CallEventOut(ORM):
    id: str
    ts_ms: int
    type: str
    payload: dict[str, Any]


class CallOut(ORM):
    id: str
    customer_id: str | None
    lead_id: str | None
    direction: str
    channel: str
    status: str
    outcome: str | None
    failure_reason: str | None
    created_at: AwareDT
    started_at: AwareDT | None
    answered_at: AwareDT | None
    ended_at: AwareDT | None
    duration_s: float | None
    languages_used: list[Any]
    language_switches: int
    interruptions: int
    silence_reprompts: int
    retries: int
    avg_response_latency_ms: float | None
    recording_path: str | None
    summary: str | None
    next_action: str | None
    sentiment: str | None


class CallListItem(CallOut):
    customer_name: str | None = None
    customer_phone: str | None = None
    lead_tier: str | None = None
    lead_score: int | None = None


class CallDetail(CallOut):
    customer: CustomerOut | None = None
    lead: LeadOut | None = None
    turns: list[TurnRecord] = []
    events: list[CallEventOut] = []
    field_changes: list[FieldChangeOut] = []


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


# --- Rules ------------------------------------------------------------------------------------------


class RuleSetIn(BaseModel):
    rules: dict[str, Any]
    activate: bool = False


class RuleSetOut(ORM):
    id: str
    name: str
    version: int
    is_active: bool
    rules: dict[str, Any]
    created_at: AwareDT


class RuleValidateIn(BaseModel):
    rules: dict[str, Any]
    sample_lead: dict[str, Any] | None = None
