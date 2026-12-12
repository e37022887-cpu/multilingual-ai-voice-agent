"""Offline, rule-based brain with the same interface as ClaudeBrain.

Used by the automated tests and for demos without an API key. It is deliberately simple:
regex extraction + templates in English, Hindi and Hinglish. Claude does this far better;
the point is that every other part of the system (state machine, contradiction handling,
scoring, storage, dashboard) can be exercised deterministically.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo
from typing import Any

from app.agent.brain import FieldUpdate, ReplyCallback, SummaryOutput, TurnContext, TurnOutput, TurnResult
from app.agent.persona import genderize
from app.agent.timefmt import callback_problem, clock_en, clock_hi, spoken_when, written_when
from app.agent.extraction import (
    format_budget,
    parse_budget,
    parse_callback_time,
    parse_interest,
    parse_location,
    parse_name,
    parse_requirement,
    parse_timeline_months,
)
from app.config import Settings

# Interest is never asked outright: it is inferred from how the caller behaves (see _infer_interest).
ASK_ORDER = ["name", "requirement", "location", "budget", "timeline", "preferred_callback_time"]

# Things keen buyers do: ask to see the place, about availability, price, loans, possession.
ENGAGED = ("site visit", "visit", "see the flat", "see it", "show me", "available", "availability", "possession",
           "loan", "emi", "booking", "token", "dekhna", "dikhao", "dikha", "kab dekh", "ready to move",
           "विज़िट", "देखना", "दिखा")
HESITANT = ("not sure", "let me think", "will think", "maybe", "depends", "confused", "pata nahi", "sochna",
            "soch ke", "dekhte hain", "dekhenge", "शायद", "सोच")

QUESTIONS = {
    "name": {
        "en": "May I know your name, please?",
        "hi": "क्या मैं आपका नाम जान सकती हूँ?",
        "hinglish": "Kya main aapka naam jaan sakti hoon?",
    },
    "requirement": {
        "en": "What kind of property are you looking for, like a 2BHK or a villa?",
        "hi": "आप किस तरह की प्रॉपर्टी देख रहे हैं, जैसे 2BHK या विला?",
        "hinglish": "Aap kis type ki property dekh rahe hain, jaise 2BHK ya villa?",
    },
    "location": {
        "en": "Which city or area would you prefer?",
        "hi": "आप कौन सा शहर या इलाका पसंद करेंगे?",
        "hinglish": "Aapko kaunsa city ya area pasand hai?",
    },
    "budget": {
        "en": "What budget do you have in mind?",
        "hi": "आपका बजट कितना है?",
        "hinglish": "Aapka budget kitna hai?",
    },
    "timeline": {
        "en": "When are you planning to buy?",
        "hi": "आप कब तक खरीदने का सोच रहे हैं?",
        "hinglish": "Aap kab tak kharidne ka soch rahe hain?",
    },
    "interest_level": {
        "en": "How keen are you, ready to visit soon or just exploring for now?",
        "hi": "आप कितने उत्सुक हैं, जल्दी साइट विज़िट करना चाहेंगे या अभी सिर्फ देख रहे हैं?",
        "hinglish": "Aap kitne interested hain, jaldi site visit karna hai ya abhi sirf dekh rahe hain?",
    },
    "preferred_callback_time": {
        "en": "When would be a good time for our property expert to call you back?",
        "hi": "हमारे प्रॉपर्टी एक्सपर्ट आपको कब कॉल करें?",
        "hinglish": "Hamare property expert aapko kab call karein?",
    },
}
LABELS = {
    "en": {"name": "name", "requirement": "requirement", "location": "location", "budget": "budget",
           "timeline": "timeline", "interest_level": "interest", "preferred_callback_time": "callback time"},
    "hi": {"name": "नाम", "requirement": "ज़रूरत", "location": "लोकेशन", "budget": "बजट",
           "timeline": "समय", "interest_level": "रुचि", "preferred_callback_time": "कॉल का समय"},
    "hinglish": {"name": "naam", "requirement": "requirement", "location": "location", "budget": "budget",
                 "timeline": "timeline", "interest_level": "interest", "preferred_callback_time": "callback time"},
}
T = {
    "ack": {"en": "Got it.", "hi": "ठीक है।", "hinglish": "Achha, theek hai."},
    "thanks_name": {"en": "Thanks, {name}.", "hi": "धन्यवाद, {name} जी।", "hinglish": "Thank you, {name} ji."},
    "updated": {
        "en": "Sure, I've updated your {label} to {value}.",
        "hi": "ठीक है, मैंने आपका {label} {value} कर दिया है।",
        "hinglish": "Theek hai, maine aapka {label} {value} kar diya.",
    },
    "clarify": {
        "en": "Earlier you mentioned {prev}, and now {new} for your {label}. Which one should I note?",
        "hi": "पहले आपने {label} {prev} बताया था, अब {new}। मैं कौन सा लिखूं?",
        "hinglish": "Pehle aapne {label} {prev} bola tha, ab {new}. Main kaunsa note karun?",
    },
    "off_topic": {
        "en": "That's a bit outside what I can help with, but I'm happy to help with your home search.",
        "hi": "यह मेरे दायरे से थोड़ा बाहर है, पर घर ढूंढने में ज़रूर मदद करूंगी।",
        "hinglish": "Yeh mere scope se thoda bahar hai, par ghar dhoondhne mein zaroor help karungi.",
    },
    "not_interested": {
        "en": "No problem at all, thank you for your time. Have a great day!",
        "hi": "कोई बात नहीं, आपके समय के लिए धन्यवाद। आपका दिन शुभ हो!",
        "hinglish": "Koi baat nahi, aapke time ke liye thank you. Have a nice day!",
    },
    "escalate": {
        "en": "Of course, I'll connect you with a senior advisor right away.",
        "hi": "ज़रूर, मैं आपको अभी एक सीनियर सलाहकार से जोड़ती हूँ।",
        "hinglish": "Zaroor, main aapko abhi ek senior advisor se connect karti hoon.",
    },
    "goodbye": {
        "en": "Thank you for your time! Have a great day.",
        "hi": "आपके समय के लिए धन्यवाद! आपका दिन शुभ हो।",
        "hinglish": "Aapke time ke liye thank you! Aapka din accha ho.",
    },
    "visit": {
        "en": "Of course, our expert will set up a site visit for you.",
        "hi": "ज़रूर, हमारे एक्सपर्ट आपके लिए साइट विज़िट तय करेंगे।",
        "hinglish": "Bilkul, hamare expert aapke liye site visit arrange karenge.",
    },
    "callback_past": {
        "en": "Oh, that time has already passed. When would suit you for a call back?",
        "hi": "वह समय तो निकल चुका है। आपको कब कॉल करना ठीक रहेगा?",
        "hinglish": "Woh time toh nikal chuka hai. Aapko kab call karna theek rahega?",
    },
    "callback_hours": {
        "en": "Our experts call between {start} and {end}. What time in that window works for you?",
        "hi": "हमारे एक्सपर्ट सुबह {start_hi} से रात {end_hi} के बीच कॉल करते हैं। उस बीच कौन सा समय ठीक रहेगा?",
        "hinglish": "Hamare experts subah {start_hi} se raat {end_hi} ke beech call karte hain. Us beech kaunsa time theek rahega?",
    },
    "close": {
        "en": "Perfect{name}. Our property expert will call you {when}. Thank you!",
        "hi": "बहुत बढ़िया{name}। हमारे एक्सपर्ट आपको {when} कॉल करेंगे। धन्यवाद!",
        "hinglish": "Perfect{name}. Hamare expert aapko {when} call karenge. Thank you!",
    },
    "unclear": {
        "en": "Sorry, I didn't quite catch that. Could you say it again?",
        "hi": "माफ़ कीजिए, मैं समझ नहीं पाई। क्या आप दोबारा बता सकते हैं?",
        "hinglish": "Sorry, main samajh nahi paayi. Kya aap dobara bata sakte hain?",
    },
}

CHANGE_CUES = ("actually", "instead", "change", "changed", "switch", "rather", "make it", "now i want",
               "i meant", "decided", "badal", "nahi nahi", "galti", "बदल", "दरअसल", "asal mein")
PICK_PREVIOUS = ("first", "earlier", "previous", "old", "keep", "pehle wala", "pehla", "purana", "पहले वाला", "पुराना")
PICK_NEW = ("second", "new", "latest", "the later", "doosra", "dusra", "naya", "abhi wala", "दूसरा", "नया")
OFF_TOPIC = ("weather", "cricket", "match", "movie", "film", "joke", "news", "politic", "election", "ipl",
             "song", "recipe", "capital of", "mausam", "kaun jeeta", "मौसम", "who won")
NOT_INTERESTED = ("not interested", "no thanks", "don't call", "do not call", "nahi chahiye", "interest nahi",
                  "मत करो", "नहीं चाहिए", "stop calling")
HUMAN = ("human", "real person", "manager", "senior", "supervisor", "insaan", "kisi aur se baat")
GOODBYE = ("bye", "goodbye", "alvida", "that's all", "thats all", "बाय", "धन्यवाद, बस")
MONEY_CUES = ("budget", "lakh", "lac", "crore", "cr", "rupees", "rs", "₹", "inr", "लाख", "करोड़", "बजट", "karod")
CALLBACK_CUES = ("call", "tomorrow", "kal", "baje", "am", "pm", "evening", "morning", "shaam", "subah",
                 "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "कल", "बजे", "शाम")


def _has(lower: str, words: tuple[str, ...]) -> bool:
    return any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", lower) for w in words)



def _spoken_value(u: FieldUpdate, now: datetime | None = None, lang: str = "en") -> str:
    """The new value as the agent should say it, not the caller's whole sentence."""
    if u.field == "budget" and (u.budget_min_inr or u.budget_max_inr):
        return format_budget(u.budget_min_inr or None, u.budget_max_inr or None) or u.value
    if u.field == "preferred_callback_time" and u.callback_time_iso and now is not None:
        return spoken_when(datetime.fromisoformat(u.callback_time_iso), now, lang)
    if u.field == "timeline" and u.timeline_months:
        return f"{u.timeline_months} month{'' if u.timeline_months == 1 else 's'}"
    return u.value

class MockBrain:
    name = "mock"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._last_asked: dict[str, str] = {}

    @staticmethod
    def _infer_interest(text: str, lower: str, record: dict[str, Any], updates: list[FieldUpdate]) -> str | None:
        """Interest judged from behaviour, like a salesperson would, not only from the words 'interested'.

        Signals: how soon they want to buy, agreeing to a callback, asking to visit or about
        availability/loans (keen); hedging or "just exploring" (lukewarm). Returns a level only when
        it differs from what is on record, so it can move up or down during the call.
        """
        current = record.get("interest_level")
        level = parse_interest(text)  # explicit words still count ("very interested", "just looking")
        if level is None:
            months = next((u.timeline_months for u in updates if u.field == "timeline" and u.timeline_months), None)
            if months is None and record.get("timeline"):
                months = parse_timeline_months(str(record["timeline"]))
            callback_now = any(u.field == "preferred_callback_time" for u in updates)
            score = 0
            if months is not None:
                score += 2 if months <= 3 else 1 if months <= 6 else -1 if months > 12 else 0
            if _has(lower, ENGAGED):
                score += 2
            if callback_now:
                score += 1
            if _has(lower, HESITANT):
                score -= 2
            if score == 0 and not (months is not None or callback_now):
                return None  # nothing to go on this turn
            level = "high" if score >= 3 else "medium" if score >= 0 else "low"
            if current == "high" and level == "medium" and score >= 1:
                return None  # don't downgrade a keen buyer on a weak signal
        return level if level != current else None

    async def respond(self, ctx: TurnContext, on_reply: ReplyCallback | None = None, *, fallback: bool = False) -> TurnResult:
        out = self._decide(ctx)
        if on_reply:
            for word in re.findall(r"\S+\s*", out.reply):
                await on_reply(word)
                await asyncio.sleep(0)
        return TurnResult(out, latency_ms=5, first_token_ms=1, model="mock")

    # ------------------------------------------------------------------------------------------

    def _decide(self, ctx: TurnContext) -> TurnOutput:
        text = ctx.customer_text
        lower = text.lower()
        lang = ctx.reply_language if ctx.reply_language in ("en", "hi", "hinglish") else "en"
        record = ctx.record
        last = self._last_asked.get(ctx.call_id)
        pending = {p["field"]: p for p in ctx.pending}
        change_cue = _has(lower, CHANGE_CUES)

        updates: list[FieldUpdate] = []

        def add(fld: str, value: str, **extra: Any) -> None:
            known = record.get("timeline" if fld == "timeline" else fld)
            spoken = (format_budget(extra.get("budget_min_inr") or None, extra.get("budget_max_inr") or None)
                      if fld == "budget" else value)
            if known and fld not in pending and str(known).strip().lower() == str(spoken).strip().lower():
                return  # repeated the same thing: nothing changed
            if fld in pending:
                ctype = "correction"
            elif not known:
                ctype = "initial"
            elif fld == "name":
                ctype = "correction"  # same rule as the orchestrator: names get corrected, not contradicted
            elif fld == "interest_level":
                ctype = "update"
            elif change_cue:
                ctype = "update"
            else:
                ctype = "contradiction"
            updates.append(FieldUpdate(field=fld, value=value, change_type=ctype, **extra))

        # 1. Answer to a pending clarification by choosing one of the two values.
        for fld, p in pending.items():
            if _has(lower, PICK_PREVIOUS) and p.get("previous"):
                updates.append(FieldUpdate(field=fld, value=p["previous"], change_type="correction"))
            elif _has(lower, PICK_NEW) and p.get("new"):
                updates.append(FieldUpdate(field=fld, value=p["new"], change_type="correction"))
        chosen = {u.field for u in updates}

        # 2. Extraction.
        if "name" not in chosen and (name := parse_name(text)):
            add("name", name)
        elif last == "name" and not record.get("name") and 1 <= len(text.split()) <= 3 and text.strip()[0].isalpha():
            add("name", text.strip().strip(".").title())
        if "requirement" not in chosen and (req := parse_requirement(text)):
            add("requirement", req)
        if "location" not in chosen and (loc := parse_location(text)):
            add("location", loc)
        if "budget" not in chosen and (_has(lower, MONEY_CUES) or last == "budget" or "budget" in pending):
            bmin, bmax = parse_budget(text)
            if bmin is not None or bmax is not None:
                add("budget", text.strip(), budget_min_inr=bmin or 0, budget_max_inr=bmax or 0)
        if "timeline" not in chosen and (months := parse_timeline_months(text)) and (
            last == "timeline" or _has(lower, ("month", "months", "year", "mahine", "saal", "immediately", "asap", "महीने", "महीना", "साल"))
        ):
            add("timeline", text.strip(), timeline_months=months)
        local_now = datetime.now(UTC).astimezone(ZoneInfo(self.settings.timezone))
        callback_issue: str | None = None
        if "preferred_callback_time" not in chosen and (last == "preferred_callback_time" or (
            _has(lower, CALLBACK_CUES) and record.get("budget")
        )):
            when = parse_callback_time(text, local_now, self.settings.timezone)
            if when:
                callback_issue = callback_problem(
                    when, local_now, self.settings.callback_start_hour, self.settings.callback_end_hour
                )
                if not callback_issue:
                    add("preferred_callback_time", text.strip(), callback_time_iso=when.isoformat())
        if not _has(lower, NOT_INTERESTED) and (level := self._infer_interest(text, lower, record, updates)):
            add("interest_level", level)

        # 3. Intent.
        if _has(lower, NOT_INTERESTED):
            intent = "not_interested"
        elif _has(lower, HUMAN):
            intent = "request_human"
        elif _has(lower, GOODBYE) and not updates:
            intent = "goodbye"
        elif _has(lower, OFF_TOPIC) and not updates:
            intent = "off_topic"
        elif any(u.change_type == "update" and u.field != "interest_level" for u in updates):
            intent = "change_requirement"
        elif updates:
            intent = "provide_info"
        elif "?" in text:
            intent = "ask_question"
        elif len(text.strip()) < 2:
            intent = "unclear"
        else:
            intent = "provide_info"

        # 4. Reply.
        projected = dict(record)
        for u in updates:
            if u.change_type != "contradiction":
                key = "timeline" if u.field == "timeline" else u.field
                projected[key] = u.value
        parts: list[str] = []
        next_action = "continue"
        stage = "discovery"
        off_topic = intent == "off_topic"

        if intent == "not_interested":
            parts.append(T["not_interested"][lang])
            next_action, stage = "end_call", "closing"
        elif intent == "request_human":
            parts.append(T["escalate"][lang])
            next_action, stage = "escalate_to_human", "closing"
        elif intent == "goodbye":
            parts.append(T["goodbye"][lang])
            next_action, stage = "end_call", "closing"
        else:
            contradictions = [u for u in updates if u.change_type == "contradiction"]
            for u in updates:
                if u.change_type == "update" and u.field != "interest_level":  # inferred silently
                    parts.append(T["updated"][lang].format(label=LABELS[lang][u.field], value=_spoken_value(u, local_now, lang)))
                elif u.field == "name" and u.change_type == "initial":
                    parts.append(T["thanks_name"][lang].format(name=u.value))
            if _has(lower, ("visit", "see the flat", "see it", "show me", "dekhna", "dikhao", "dikha", "विज़िट", "देखना")):
                parts.append(T["visit"][lang])
            elif parts == [] and updates:
                parts.append(T["ack"][lang])
            if off_topic:
                parts.append(T["off_topic"][lang])
            if intent == "unclear":
                parts = [T["unclear"][lang]]

            still_pending = [p for f, p in pending.items() if f not in {u.field for u in updates}]
            if contradictions or still_pending:
                # One question per turn: settle the oldest open conflict first.
                if still_pending:
                    p = still_pending[0]
                    target = (p["field"], p["previous"], p["new"])
                else:
                    c = contradictions[0]
                    prev = record.get("timeline" if c.field == "timeline" else c.field)
                    new_val = c.value
                    if c.field == "budget" and (c.budget_min_inr or c.budget_max_inr):
                        new_val = format_budget(c.budget_min_inr or None, c.budget_max_inr or None)
                    target = (c.field, prev, new_val)
                parts.append(T["clarify"][lang].format(label=LABELS[lang][target[0]], prev=target[1], new=target[2]))
                self._last_asked[ctx.call_id] = target[0]
                next_action, stage = "clarify", "qualification"
            elif callback_issue:
                parts.append(T["callback_" + callback_issue][lang].format(
                    start=clock_en(local_now.replace(hour=self.settings.callback_start_hour, minute=0)),
                    end=clock_en(local_now.replace(hour=self.settings.callback_end_hour, minute=0)),
                    start_hi=clock_hi(local_now.replace(hour=self.settings.callback_start_hour, minute=0), lang == "hi"),
                    end_hi=clock_hi(local_now.replace(hour=self.settings.callback_end_hour, minute=0), lang == "hi"),
                ))
                self._last_asked[ctx.call_id] = "preferred_callback_time"
            elif intent != "unclear":
                missing = [f for f in ASK_ORDER if not projected.get(f)]
                if missing:
                    nxt = missing[0]
                    parts.append(QUESTIONS[nxt][lang])
                    self._last_asked[ctx.call_id] = nxt
                    stage = "discovery" if nxt in ("name", "requirement", "location") else "qualification"
                else:
                    name = projected.get("name")
                    cb_iso = next((u.callback_time_iso for u in updates if u.field == "preferred_callback_time"), None)
                    when = cb_iso or projected.get("preferred_callback_time") or ""
                    try:
                        when = spoken_when(datetime.fromisoformat(when), local_now, lang)
                    except (TypeError, ValueError):
                        pass
                    parts.append(T["close"][lang].format(name=f", {name}" if name else "", when=when))
                    next_action, stage = "schedule_callback", "closing"

        reply = genderize(" ".join(parts) or T["unclear"][lang], self.settings.agent_gender)
        return TurnOutput(
            reply=reply,
            reply_romanized="",
            language=lang,
            intent=intent,
            field_updates=updates,
            off_topic=off_topic,
            sentiment="negative" if intent in ("not_interested", "request_human") else "positive" if updates else "neutral",
            stage=stage,
            next_action=next_action,
        )

    async def summarize(self, transcript: str, record: dict[str, Any]) -> SummaryOutput:
        def show(k: str, v: Any) -> Any:
            if k == "preferred_callback_time":
                try:
                    return written_when(datetime.fromisoformat(str(v)))
                except ValueError:
                    return v
            return v

        bits = [f"{k.replace('_', ' ')}: {show(k, v)}" for k, v in record.items() if v and k != "unconfirmed_fields"]
        summary = "Customer details captured - " + "; ".join(bits) + "." if bits else "No customer details were captured."
        if record.get("unconfirmed_fields"):
            summary += f" Unconfirmed: {', '.join(record['unconfirmed_fields'])}."
        return SummaryOutput(summary=summary, next_action="none", sentiment="neutral", key_facts=[])

    async def compress(self, transcript: str) -> str:
        return "Earlier in the call: " + json.dumps(transcript[-600:], ensure_ascii=False)
