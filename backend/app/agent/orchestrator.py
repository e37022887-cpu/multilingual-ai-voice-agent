"""Per-call orchestrator.

`CallSession` owns one live call. It is transport-agnostic: the REST text API (Step 2) and the
voice WebSocket (Step 3) both drive it through the same methods:

    start()                      -> greeting text
    handle_customer_text(text)   -> one full turn (understand, update record, score, reply)
    handle_silence()             -> reprompt, or end with SILENCE_TIMEOUT
    handle_barge_in(heard_text)  -> trim the interrupted agent turn to what was heard
    end(...)                     -> final outcome, summary, long-term memory
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.agent.brain import Brain, BrainError, TurnContext, TurnOutput, TurnResult
from app.agent.clarification import AppliedChange, LeadState, Pending, apply_updates
from app.agent.language import LanguageTracker, detect_language
from app.agent.persona import genderize
from app.agent.memory import ConversationMemory
from app.config import Settings
from app.db.models import Call, CallEvent, Customer, CustomerMemory, FieldChange, Lead, TranscriptTurn
from app.db.session import session_factory
from app.qualification.engine import QualificationResult, evaluate
from app.services.events import EventBus
from app.services.store import as_aware, get_active_rule_set

log = logging.getLogger(__name__)

ReplyCallback = Callable[[str], Awaitable[None]]
TERMINAL_ACTIONS = {"end_call", "schedule_callback", "escalate_to_human"}

LINES: dict[str, dict[str, str]] = {
    "greet_inbound": {
        "en": "Thank you for calling {company}, this is {agent}. This call may be recorded for quality. How can I help you today?",
        "hi": "{company} में कॉल करने के लिए धन्यवाद, मैं {agent} बोल रही हूँ। यह कॉल गुणवत्ता के लिए रिकॉर्ड की जा सकती है। मैं आपकी क्या मदद कर सकती हूँ?",
        "hinglish": "{company} mein call karne ke liye thank you, main {agent} baat kar rahi hoon. Yeh call quality ke liye record ho sakti hai. Main aapki kya help kar sakti hoon?",
    },
    "greet_outbound": {
        "en": "Hello! This is {agent} calling from {company}. This call may be recorded for quality. Is this a good time to talk about your property search?",
        "hi": "नमस्ते! मैं {company} से {agent} बोल रही हूँ। यह कॉल गुणवत्ता के लिए रिकॉर्ड की जा सकती है। क्या प्रॉपर्टी के बारे में बात करने का यह सही समय है?",
        "hinglish": "Hello! Main {company} se {agent} bol rahi hoon. Yeh call quality ke liye record ho sakti hai. Kya property ke baare mein baat karne ka yeh sahi time hai?",
    },
    "greet_returning": {
        "en": "Hello {name}, this is {agent} from {company}. Last time you mentioned {recap}. Is that still what you're looking for?",
        "hi": "नमस्ते {name} जी, मैं {company} से {agent} बोल रही हूँ। पिछली बार आपने {recap} बताया था। क्या अब भी वही चाहिए?",
        "hinglish": "Hello {name} ji, main {company} se {agent} bol rahi hoon. Pichhli baar aapne {recap} bataya tha. Kya ab bhi wahi chahiye?",
    },
    "filler": {"en": "One moment, please.", "hi": "एक पल रुकिए।", "hinglish": "Ek second, please."},
    "unclear": {
        "en": "Sorry, I didn't catch that. Could you please repeat?",
        "hi": "माफ़ कीजिए, मैं सुन नहीं पाई। क्या आप दोबारा बोल सकते हैं?",
        "hinglish": "Sorry, main sun nahi paayi. Kya aap dobara bol sakte hain?",
    },
    "unclear_goodbye": {
        "en": "I'm having trouble hearing you, so I'll ask our team to call you back. Goodbye!",
        "hi": "आवाज़ साफ़ नहीं आ रही, हमारी टीम आपको वापस कॉल करेगी। धन्यवाद!",
        "hinglish": "Awaaz clear nahi aa rahi, hamari team aapko call back karegi. Thank you!",
    },
    "silence_1": {"en": "Hello, are you still there?", "hi": "हैलो, क्या आप लाइन पर हैं?", "hinglish": "Hello, kya aap line par hain?"},
    "silence_2": {
        "en": "I can't hear anything. If you can hear me, please say something.",
        "hi": "मुझे कुछ सुनाई नहीं दे रहा। अगर आप सुन पा रहे हैं तो कुछ बोलिए।",
        "hinglish": "Mujhe kuch sunai nahi de raha. Agar aap sun pa rahe hain toh kuch boliye.",
    },
    "silence_goodbye": {
        "en": "It seems we got disconnected. We'll call you back later. Goodbye!",
        "hi": "लगता है कॉल कट गई है। हम आपको बाद में कॉल करेंगे। धन्यवाद!",
        "hinglish": "Lagta hai call disconnect ho gayi. Hum aapko baad mein call karenge. Bye!",
    },
    "llm_goodbye": {
        "en": "Sorry, I'm having a technical problem. Our team will call you back shortly.",
        "hi": "माफ़ कीजिए, तकनीकी समस्या आ रही है। हमारी टीम जल्द ही आपको कॉल करेगी।",
        "hinglish": "Sorry, technical problem aa rahi hai. Hamari team jaldi aapko call karegi.",
    },
    "off_topic_close": {
        "en": "I'll let you go for now and have an expert call you back when it suits you. Thank you!",
        "hi": "अभी के लिए इतना ही, हमारे एक्सपर्ट आपकी सुविधा से कॉल करेंगे। धन्यवाद!",
        "hinglish": "Abhi ke liye itna hi, hamare expert aapki convenience pe call karenge. Thank you!",
    },
}

# Field names in rules (engine facts) -> agent field names
RULE_FIELD_TO_AGENT = {"timeline_months": "timeline", "budget": "budget"}


def _line(key: str, lang: str, **kw: Any) -> str:
    table = LINES[key]
    return table.get(lang, table["en"]).format(**kw)


@dataclass
class TurnOutcome:
    reply: str
    language: str
    intent: str | None = None
    next_action: str = "continue"
    ended: bool = False
    status: str | None = None
    outcome: str | None = None
    failure_reason: str | None = None
    field_changes: list[dict[str, Any]] = field(default_factory=list)
    lead: dict[str, Any] = field(default_factory=dict)
    qualification: dict[str, Any] = field(default_factory=dict)
    pending_clarifications: list[dict[str, Any]] = field(default_factory=list)
    off_topic: bool = False
    language_switched: bool = False
    latency_ms: int | None = None
    filler: str | None = None


class CallEndedError(Exception):
    pass


class CallSession:
    def __init__(self, call_id: str, brain: Brain, settings: Settings, bus: EventBus) -> None:
        self.call_id = call_id
        self.brain = brain
        self.settings = settings
        self.bus = bus
        self.lock = asyncio.Lock()
        self.memory = ConversationMemory(window=settings.history_window_turns)
        self.pending: dict[str, Pending] = {}
        self.lang = LanguageTracker("en")
        self.lead_state = LeadState()
        self.rules: dict[str, Any] = {}
        self.rule_set_id: str | None = None
        self.long_term: list[str] = []
        self.returning = False
        self.direction = "inbound"
        self.customer_id: str | None = None
        self.lead_id: str | None = None
        self.seq = 0
        self.stage = "intro"
        self.not_interested = False
        self.last_next_action: str | None = None
        self.last_sentiment: str | None = None
        self.clarify_retries = 0
        self.silence_count = 0
        self.off_topic_streak = 0
        self.interrupted_note: str | None = None
        self.counters = {"interruptions": 0, "silence_reprompts": 0, "retries": 0}
        self.latencies: list[int] = []
        self.qualification: QualificationResult | None = None
        self.started_mono = time.monotonic()
        self.started_at: datetime | None = None
        self.ended = False
        self.post_call_task: asyncio.Task | None = None
        self._last_agent_turn_id: str | None = None

    # --- helpers -----------------------------------------------------------------------------------

    def _ms(self) -> int:
        return int((time.monotonic() - self.started_mono) * 1000)

    def _now(self) -> datetime:
        return datetime.now(UTC)

    async def _event(self, db: Any, type_: str, **payload: Any) -> None:
        db.add(CallEvent(call_id=self.call_id, ts_ms=self._ms(), type=type_, payload=payload))
        self.bus.publish({"type": "call_event", "call_id": self.call_id, "event": type_, "payload": payload})

    def _next_seq(self) -> int:
        self.seq += 1
        return self.seq

    async def _add_turn(self, db: Any, speaker: str, text: str, **kw: Any) -> TranscriptTurn:
        turn = TranscriptTurn(call_id=self.call_id, seq=self._next_seq(), speaker=speaker, text=text, **kw)
        db.add(turn)
        await db.flush()
        if speaker == "agent":
            self._last_agent_turn_id = turn.id
        self.bus.publish(
            {"type": "transcript", "call_id": self.call_id, "speaker": speaker, "text": text,
             "language": kw.get("language"), "seq": turn.seq}
        )
        return turn

    async def log_event(self, type_: str, **payload: Any) -> None:
        """Record a call event from outside a turn (the voice pipeline uses this)."""
        async with session_factory()() as db:
            await self._event(db, type_, **payload)
            await db.commit()

    async def _save_counters(self, db: Any) -> None:
        """Keep live counters on the call row so the dashboard sees them during the call."""
        call = await db.get(Call, self.call_id)
        if call is not None:
            call.languages_used = list(self.lang.used)
            call.language_switches = self.lang.switches
            call.interruptions = self.counters["interruptions"]
            call.silence_reprompts = self.counters["silence_reprompts"]
            call.retries = self.counters["retries"]
            if self.latencies:
                call.avg_response_latency_ms = round(sum(self.latencies) / len(self.latencies), 1)

    def _qualify(self) -> QualificationResult:
        intent = "not_interested" if self.not_interested else None
        self.qualification = evaluate(self.lead_state.facts(intent=intent), self.rules)
        return self.qualification

    def _ask_next(self, q: QualificationResult) -> list[str]:
        order: list[str] = []
        for f in q.missing_fields + [o["field"] for o in q.open_opportunities]:
            name = RULE_FIELD_TO_AGENT.get(f, f)
            if name in {"name", "requirement", "location", "budget", "timeline", "preferred_callback_time"} and name not in order:
                order.append(name)
        for f in ("requirement", "location", "budget", "timeline", "preferred_callback_time"):
            if f not in order:
                order.append(f)
        return [f for f in order if not self.lead_state.is_known(f)][:3]

    def _snapshot(self) -> dict[str, Any]:
        return self.lead_state.record()

    # --- lifecycle ---------------------------------------------------------------------------------

    async def load(self) -> None:
        async with session_factory()() as db:
            call = (
                await db.execute(
                    select(Call)
                    .where(Call.id == self.call_id)
                    .options(selectinload(Call.customer).selectinload(Customer.memories), selectinload(Call.lead))
                )
            ).scalars().first()
            if call is None:
                raise KeyError(self.call_id)
            if call.status in ("completed", "failed", "dropped"):
                raise CallEndedError(self.call_id)
            rs = await get_active_rule_set(db)
            self.rules, self.rule_set_id = rs.rules, rs.id
            self.direction = call.direction
            self.customer_id = call.customer_id
            self.lead_id = call.lead_id
            customer, lead = call.customer, call.lead
            if lead is not None:
                self.lead_state = LeadState.from_lead(lead, customer, self.settings.timezone)
                self.lead_state.preferred_callback_time = as_aware(self.lead_state.preferred_callback_time)
            if customer is not None:
                if customer.preferred_language:
                    self.lang = LanguageTracker(customer.preferred_language)
                self.long_term = [m.content for m in customer.memories[-8:]]
                previous_calls = await db.scalar(
                    select(func.count(Call.id)).where(Call.customer_id == customer.id, Call.id != self.call_id, Call.status != "queued")
                )
                self.returning = bool(previous_calls) and bool(self.lead_state.requirement or self.long_term)
            self.seq = int(await db.scalar(select(func.max(TranscriptTurn.seq)).where(TranscriptTurn.call_id == self.call_id)) or 0)
            self._qualify()

    def _line(self, key: str, lang: str, **kw: Any) -> str:
        return genderize(_line(key, lang, **kw), self.settings.agent_gender)

    async def start(self) -> str:
        lang = self.lang.current
        kw = {"company": self.settings.company_name, "agent": self.settings.agent_name}
        if self.returning and self.lead_state.name:
            recap_bits = [b for b in (self.lead_state.requirement, self.lead_state.location and f"in {self.lead_state.location}",
                                      self.lead_state.display("budget") and f"around {self.lead_state.display('budget')}") if b]
            greeting = self._line("greet_returning", lang, name=self.lead_state.name, recap=" ".join(recap_bits) or "your property search", **kw)
        else:
            greeting = self._line("greet_outbound" if self.direction == "outbound" else "greet_inbound", lang, **kw)
        self.started_mono = time.monotonic()
        self.started_at = self._now()
        async with session_factory()() as db:
            call = await db.get(Call, self.call_id)
            assert call is not None
            call.status = "in_progress"
            call.started_at = call.started_at or self.started_at
            call.answered_at = self.started_at
            call.languages_used = list(self.lang.used)
            await self._event(db, "state_change", state="greeting", returning=self.returning)
            await self._add_turn(db, "agent", greeting, language=lang)
            await db.commit()
        self.memory.add("assistant", greeting)
        self.bus.publish({"type": "call_started", "call_id": self.call_id})
        return greeting

    # --- one customer turn -----------------------------------------------------------------------

    def _context(self, text: str, detected: str) -> TurnContext:
        q = self.qualification or self._qualify()
        ask_next = self._ask_next(q)
        local_now = self._now().astimezone(ZoneInfo(self.settings.timezone))
        notes: list[str] = []
        if self.interrupted_note:
            notes.append(f"You were interrupted. The customer only heard: \"{self.interrupted_note}\"")
        if self.off_topic_streak >= self.settings.max_consecutive_off_topic:
            notes.append("The customer has been off-topic for several turns: redirect firmly but politely.")
        if self.returning:
            notes.append("This is a returning customer; the record below comes from earlier calls.")
        state = {
            "now": local_now.isoformat(timespec="minutes"),
            "today": local_now.strftime("%A %d %B %Y"),
            "callback_hours": f"{self.settings.callback_start_hour}:00-{self.settings.callback_end_hour}:00 local time",
            "reply_language": self.lang.current,
            "detected_language": detected,
            "stage": self.stage,
            "direction": self.direction,
            "customer_record": self._snapshot(),
            "pending_clarifications": [p.public() for p in self.pending.values()],
            "qualification": {
                "tier": q.tier,
                "score": f"{q.score}/{q.max_score}",
                "status": q.status,
                "ask_next": ask_next,
            },
            "known_from_previous_calls": self.long_term,
            "earlier_in_this_call": self.memory.rolling_summary or None,
            "notes": notes,
        }
        history = self.memory.history()[:-1]  # the latest customer message is sent separately
        return TurnContext(
            call_id=self.call_id,
            customer_text=text,
            reply_language=self.lang.current,
            call_state=state,
            history=history,
            record=self._snapshot(),
            pending=[p.public() for p in self.pending.values()],
            ask_next=ask_next,
        )

    async def _think(self, ctx: TurnContext, on_reply: ReplyCallback | None, on_filler: ReplyCallback | None) -> tuple[TurnResult | None, str | None]:
        """Run the brain with retries. Returns (result, filler_said)."""
        attempts = self.settings.llm_max_retries + 1
        filler_said = None
        for attempt in range(attempts):
            use_fallback = attempt == attempts - 1 and attempt > 0
            try:
                return await self.brain.respond(ctx, on_reply, fallback=use_fallback), filler_said
            except BrainError as e:
                self.counters["retries"] += 1
                async with session_factory()() as db:
                    await self._event(db, "llm_timeout" if "timed out" in str(e) else "retry",
                                      attempt=attempt + 1, error=str(e)[:300], fallback_model=use_fallback)
                    await self._save_counters(db)
                    await db.commit()
                if e.partial_reply:
                    # The customer already heard part of a reply: finish with what was said
                    # rather than starting over, and keep the record unchanged this turn.
                    out = TurnOutput(reply=e.partial_reply, language=self.lang.current, intent="unclear")
                    return TurnResult(out, latency_ms=0, first_token_ms=None, model="partial"), filler_said
                if attempt < attempts - 1:
                    if filler_said is None:
                        filler_said = self._line("filler", self.lang.current)
                        if on_filler:
                            await on_filler(filler_said)
                    await asyncio.sleep(min(0.5 * 2**attempt, 2.0))
        return None, filler_said

    async def handle_customer_text(
        self,
        text: str,
        *,
        language: str | None = None,
        confidence: float | None = None,
        start_ms: int | None = None,
        end_ms: int | None = None,
        on_reply: ReplyCallback | None = None,
        on_filler: ReplyCallback | None = None,
    ) -> TurnOutcome:
        async with self.lock:
            if self.ended:
                raise CallEndedError(self.call_id)
            text = (text or "").strip()

            # Unclear audio: empty transcript or low STT confidence.
            if not text or (confidence is not None and confidence < self.settings.stt_min_confidence):
                return await self._handle_unclear(text, confidence, on_reply)
            self.clarify_retries = 0
            self.silence_count = 0

            detected = language or detect_language(text)
            switched = self.lang.observe(detected, text)
            async with session_factory()() as db:
                customer_turn = await self._add_turn(
                    db, "customer", text, language=detected, stt_confidence=confidence, start_ms=start_ms, end_ms=end_ms
                )
                if switched:
                    await self._event(db, "language_switch", to=self.lang.current, text=text[:120])
                    await self._save_counters(db)
                await db.commit()
                customer_turn_id = customer_turn.id
            self.memory.add("user", text)

            ctx = self._context(text, detected)
            self.interrupted_note = None
            result, filler = await self._think(ctx, on_reply, on_filler)
            if result is None:
                reply = self._line("llm_goodbye", self.lang.current)
                if on_reply:
                    await on_reply(reply)
                async with session_factory()() as db:
                    await self._add_turn(db, "agent", reply, language=self.lang.current)
                    await db.commit()
                self.memory.add("assistant", reply)
                summary = await self.end(failure_reason="LLM_ERROR")
                return TurnOutcome(reply=reply, language=self.lang.current, ended=True, filler=filler, **summary)

            return await self._apply_result(result, customer_turn_id, switched, filler)

    async def _apply_result(self, result: TurnResult, customer_turn_id: str, switched: bool, filler: str | None) -> TurnOutcome:
        out = result.output
        now = self._now()
        changes = apply_updates(
            self.lead_state, self.pending, out.field_updates, now=now, tz=self.settings.timezone,
            max_asks=self.settings.max_unresolved_clarification_asks,
            hours=(self.settings.callback_start_hour, self.settings.callback_end_hour),
        )
        if out.intent == "not_interested":
            self.not_interested = True
        q = self._qualify()
        self.stage = out.stage or self.stage
        self.last_next_action = out.next_action
        self.last_sentiment = out.sentiment
        if result.latency_ms:
            self.latencies.append(result.first_token_ms or result.latency_ms)

        next_action = out.next_action
        reply = out.reply
        self.off_topic_streak = self.off_topic_streak + 1 if out.off_topic else 0
        forced_close = False
        if self.off_topic_streak >= self.settings.max_consecutive_off_topic + 2 and next_action == "continue":
            forced_close = True
            reply = reply + " " + self._line("off_topic_close", self.lang.current)
            next_action = "end_call"

        async with session_factory()() as db:
            cturn = await db.get(TranscriptTurn, customer_turn_id)
            if cturn is not None:
                cturn.intent = out.intent
            await self._add_turn(
                db, "agent", reply, language=out.language, text_romanized=out.reply_romanized or None,
                latency_ms=result.first_token_ms or result.latency_ms,
            )
            lead = await db.get(Lead, self.lead_id) if self.lead_id else None
            customer = await db.get(Customer, self.customer_id) if self.customer_id else None
            if lead is not None:
                self.lead_state.apply_to(lead, customer)
                self._store_qualification(lead, q)
                for ch in changes:
                    db.add(self._field_change_row(ch))
            for ch in changes:
                if ch.change_type == "contradiction":
                    await self._event(db, "contradiction", field=ch.field, previous=ch.old, new=ch.new)
                elif ch.change_type == "correction":
                    await self._event(db, "clarification_resolved", field=ch.field, value=ch.new)
                elif ch.change_type == "unconfirmed":
                    await self._event(db, "clarification_unresolved", field=ch.field, kept=ch.new)
                elif ch.change_type == "update":
                    await self._event(db, "requirement_change", field=ch.field, previous=ch.old, new=ch.new)
            if out.off_topic:
                await self._event(db, "off_topic", streak=self.off_topic_streak)
            if result.refused:
                await self._event(db, "llm_refusal")
            await self._save_counters(db)
            await db.commit()

        self.memory.add("assistant", reply)
        self.memory.maybe_compress(self.brain)
        self.bus.publish({"type": "lead_update", "call_id": self.call_id, "lead": self._snapshot(), "qualification": q.to_dict()})

        outcome = TurnOutcome(
            reply=reply,
            language=out.language,
            intent=out.intent,
            next_action=next_action,
            field_changes=[ch.__dict__ for ch in changes],
            lead=self._snapshot(),
            qualification=q.to_dict(),
            pending_clarifications=[p.public() for p in self.pending.values()],
            off_topic=out.off_topic,
            language_switched=switched,
            latency_ms=result.first_token_ms or result.latency_ms,
            filler=filler,
        )
        if next_action in TERMINAL_ACTIONS:
            summary = await self.end(next_action=next_action)
            outcome.ended = True
            outcome.status = summary["status"]
            outcome.outcome = summary["outcome"]
            outcome.failure_reason = summary["failure_reason"]
        elif forced_close:
            pass
        return outcome

    def _field_change_row(self, ch: AppliedChange) -> FieldChange:
        return FieldChange(
            lead_id=self.lead_id, call_id=self.call_id, turn_seq=self.seq, field=ch.field,
            old_value=ch.old, new_value=ch.new, change_type=ch.change_type, resolved=ch.resolved,
        )

    def _store_qualification(self, lead: Lead, q: QualificationResult) -> None:
        lead.score = q.score
        lead.tier = q.tier
        lead.qualification_status = q.status
        lead.qualification_details = q.to_dict()
        lead.rule_set_id = self.rule_set_id

    async def _handle_unclear(self, text: str, confidence: float | None, on_reply: ReplyCallback | None) -> TurnOutcome:
        self.clarify_retries += 1
        self.counters["retries"] += 1
        give_up = self.clarify_retries > self.settings.max_clarify_retries
        reply = self._line("unclear_goodbye" if give_up else "unclear", self.lang.current)
        if on_reply:
            await on_reply(reply)
        async with session_factory()() as db:
            if text:
                await self._add_turn(db, "customer", text, stt_confidence=confidence, intent="unclear")
            await self._event(db, "retry", kind="unclear_audio", confidence=confidence, attempt=self.clarify_retries)
            await self._add_turn(db, "agent", reply, language=self.lang.current)
            await self._save_counters(db)
            await db.commit()
        self.memory.add("assistant", reply)
        if give_up:
            summary = await self.end(failure_reason="UNCLEAR_AUDIO")
            return TurnOutcome(reply=reply, language=self.lang.current, intent="unclear", ended=True, **summary)
        return TurnOutcome(reply=reply, language=self.lang.current, intent="unclear", next_action="clarify",
                           lead=self._snapshot(), qualification=self.qualification.to_dict() if self.qualification else {})

    # --- silence & barge-in ------------------------------------------------------------------------

    async def handle_silence(self) -> TurnOutcome:
        async with self.lock:
            if self.ended:
                raise CallEndedError(self.call_id)
            self.silence_count += 1
            give_up = self.silence_count > self.settings.max_silence_reprompts
            key = "silence_goodbye" if give_up else ("silence_1" if self.silence_count == 1 else "silence_2")
            reply = self._line(key, self.lang.current)
            if not give_up:
                self.counters["silence_reprompts"] += 1
            async with session_factory()() as db:
                await self._event(db, "silence_reprompt" if not give_up else "silence_timeout", count=self.silence_count)
                await self._add_turn(db, "agent", reply, language=self.lang.current)
                await self._save_counters(db)
                await db.commit()
            self.memory.add("assistant", reply)
            if give_up:
                summary = await self.end(failure_reason="SILENCE_TIMEOUT")
                return TurnOutcome(reply=reply, language=self.lang.current, ended=True, **summary)
            return TurnOutcome(reply=reply, language=self.lang.current, next_action="continue")

    async def handle_barge_in(self, heard_text: str) -> None:
        """The customer spoke over the agent. Keep only the words they heard, in memory and in
        the transcript, so the agent doesn't assume they heard the rest."""
        heard = heard_text.strip()
        self.counters["interruptions"] += 1
        self.memory.replace_last_assistant((heard + " ...") if heard else "(interrupted before speaking)")
        self.interrupted_note = heard or "(nothing)"
        async with session_factory()() as db:
            if self._last_agent_turn_id:
                turn = await db.get(TranscriptTurn, self._last_agent_turn_id)
                if turn is not None:
                    full = turn.text
                    turn.interrupted = True
                    turn.text = (heard + " …") if heard else "…"
                    await self._event(db, "barge_in", heard_chars=len(heard), full_reply=full)
            await self._save_counters(db)
            await db.commit()

    # --- end of call -----------------------------------------------------------------------------------

    def _decide_outcome(self, next_action: str | None, failure_reason: str | None) -> tuple[str, str | None, str | None]:
        """Returns (status, outcome, failure_reason)."""
        q = self.qualification or self._qualify()
        if failure_reason == "DROPPED":
            status = "dropped"
        elif failure_reason in {"LLM_ERROR", "STT_ERROR", "NO_ANSWER", "SILENCE_TIMEOUT", "UNCLEAR_AUDIO"}:
            status = "failed"
        else:
            status = "completed"

        if next_action == "escalate_to_human":
            outcome = "escalated"
        elif q.status == "disqualified":
            outcome = "not_interested" if q.disqualified_reason == "NOT_INTERESTED" else "unqualified"
            failure_reason = failure_reason or "UNQUALIFIED"
        elif q.status == "qualified":
            outcome = "qualified"
        elif self.lead_state.is_known("preferred_callback_time") or next_action == "schedule_callback":
            outcome = "callback_scheduled"
        elif q.status == "nurture":
            outcome = "nurture"
        elif status == "completed":
            outcome = "unqualified"
        else:
            outcome = None
        return status, outcome, failure_reason

    async def end(self, *, next_action: str | None = None, failure_reason: str | None = None) -> dict[str, Any]:
        """Close the call. Safe to call twice. The LLM summary runs in `post_call_task`."""
        if self.ended:
            return {"status": None, "outcome": None, "failure_reason": failure_reason}
        self.ended = True
        status, outcome, failure_reason = self._decide_outcome(next_action or self.last_next_action, failure_reason)
        ended_at = self._now()
        async with session_factory()() as db:
            call = await db.get(Call, self.call_id)
            assert call is not None
            started = as_aware(call.started_at) or ended_at
            call.status = status
            call.outcome = outcome
            call.failure_reason = failure_reason
            call.ended_at = ended_at
            call.duration_s = round((ended_at - started).total_seconds(), 2)
            await self._save_counters(db)
            call.next_action = next_action or self.last_next_action
            call.sentiment = self.last_sentiment
            customer = await db.get(Customer, self.customer_id) if self.customer_id else None
            if customer is not None:
                customer.preferred_language = self.lang.current
            await self._event(db, "state_change", state="ended", status=status, outcome=outcome, failure_reason=failure_reason)
            await db.commit()
        self.bus.publish({"type": "call_ended", "call_id": self.call_id, "status": status, "outcome": outcome,
                          "failure_reason": failure_reason})
        self.post_call_task = asyncio.create_task(self._post_call())
        return {"status": status, "outcome": outcome, "failure_reason": failure_reason}

    async def _post_call(self) -> None:
        transcript = "\n".join(
            f"{'Customer' if t.role == 'user' else 'Agent'}: {t.content}" for t in self.memory.turns
        )
        record = self._snapshot()
        try:
            summary = await self.brain.summarize(transcript, record)
        except Exception:  # noqa: BLE001 - never lose the call because the summary failed
            log.exception("summary failed for call %s", self.call_id)
            from app.agent.brain import SummaryOutput

            summary = SummaryOutput(summary="Summary unavailable (summarizer error).")
        async with session_factory()() as db:
            call = await db.get(Call, self.call_id)
            if call is not None:
                call.summary = summary.summary
                if summary.sentiment:
                    call.sentiment = call.sentiment or summary.sentiment
            if self.customer_id and summary.summary:
                db.add(CustomerMemory(customer_id=self.customer_id, source_call_id=self.call_id,
                                      kind="call_summary", content=summary.summary))
                for fact in summary.key_facts[:6]:
                    db.add(CustomerMemory(customer_id=self.customer_id, source_call_id=self.call_id, kind="fact", content=fact))
            await db.commit()
        self.bus.publish({"type": "call_summary", "call_id": self.call_id, "summary": summary.summary})


class SessionRegistry:
    """Live calls in this process."""

    def __init__(self) -> None:
        self._sessions: dict[str, CallSession] = {}
        self._lock = asyncio.Lock()

    async def get_or_load(self, call_id: str, brain: Brain, settings: Settings, bus: EventBus) -> CallSession:
        async with self._lock:
            session = self._sessions.get(call_id)
            if session is None or session.ended:
                session = CallSession(call_id, brain, settings, bus)
                await session.load()
                self._sessions[call_id] = session
            return session

    def get(self, call_id: str) -> CallSession | None:
        return self._sessions.get(call_id)

    def live_count(self) -> int:
        return sum(1 for s in self._sessions.values() if s.started_at is not None and not s.ended)

    def discard(self, call_id: str) -> None:
        self._sessions.pop(call_id, None)
