"""Normalizers that turn spoken values into structured data.

Claude returns both the raw phrase and its own normalized numbers; these functions are the
deterministic backstop (and the whole extractor in mock mode). They understand English,
romanized Hindi and Devanagari forms: "50 lakh", "pachaas lakh", "पचास लाख", "1.2 cr",
"half a crore", "kal shaam 5 baje", "next Monday 11am", "teen mahine".
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

LAKH = 100_000
CRORE = 10_000_000

NUMBER_WORDS: dict[str, float] = {
    # English
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "twenty-five": 25, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "seventy-five": 75, "eighty": 80, "ninety": 90, "hundred": 100, "half": 0.5, "a": 1, "an": 1,
    # Romanized Hindi
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6,
    "che": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12, "pandrah": 15,
    "bees": 20, "pachchees": 25, "pacchis": 25, "pachis": 25, "tees": 30, "paintees": 35,
    "chalees": 40, "chalis": 40, "paintalis": 45, "pachaas": 50, "pachas": 50, "pachpan": 55,
    "saath": 60, "sath": 60, "painsath": 65, "sattar": 70, "pachattar": 75, "assi": 80,
    "pachasi": 85, "nabbe": 90, "sau": 100, "dedh": 1.5, "dhai": 2.5, "aadha": 0.5, "adha": 0.5,
    # Devanagari
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "सात": 7, "आठ": 8,
    "नौ": 9, "दस": 10, "बीस": 20, "पच्चीस": 25, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60,
    "सत्तर": 70, "अस्सी": 80, "नब्बे": 90, "सौ": 100, "डेढ़": 1.5, "ढाई": 2.5, "आधा": 0.5,
}
UNIT_WORDS: dict[str, int] = {
    "lakh": LAKH, "lakhs": LAKH, "lac": LAKH, "lacs": LAKH, "l": LAKH, "lk": LAKH, "लाख": LAKH,
    "crore": CRORE, "crores": CRORE, "cr": CRORE, "crs": CRORE, "karod": CRORE, "karoda": CRORE,
    "करोड़": CRORE, "करोड": CRORE,
    "k": 1_000, "thousand": 1_000, "hazaar": 1_000, "hazar": 1_000, "हज़ार": 1_000, "हजार": 1_000,
    "million": 1_000_000, "mn": 1_000_000, "m": 1_000_000,
}

_TOKEN = re.compile(r"\d+(?:[.,]\d+)*|[A-Za-zऀ-ॿ][A-Za-zऀ-ॿ़-]*")
_UPPER_HINTS = ("under", "below", "upto", "up to", "max", "maximum", "within", "less than", "tak", "से कम", "andar")
_LOWER_HINTS = ("above", "over", "more than", "at least", "minimum", "min", "se upar", "se zyada")


def _to_number(token: str) -> float | None:
    t = token.lower()
    if re.fullmatch(r"\d+(?:[.,]\d+)*", t):
        # "50,00,000" (Indian grouping) or "1.5"
        if "," in t:
            return float(t.replace(",", ""))
        return float(t)
    return NUMBER_WORDS.get(t)


_NOT_MONEY = re.compile(
    r"\b\d+(?:\.\d+)?\s*-?\s*(?:bhk|rk|bed(?:room)?s?|br|sq\.?\s*f(?:ee)?t|sqft|square\s+feet|floors?|"
    r"months?|mahine|mahina|years?|saal|days?|weeks?|din|hafte|am|pm|baje|o'?clock|minutes?|kms?|km)\b"
    r"|\d+(?:\.\d+)?\s*(?:महीने|महीना|साल|बजे|दिन)",
    re.IGNORECASE,
)


_TIME_LEAD = re.compile(
    r"\b(?:within|in|under|before|less than|upto|up to)\s+(?=(?:\d+(?:\.\d+)?|a|one|two|three|six|do|teen)\s*"
    r"(?:months?|mahine|mahina|years?|saal|days?|weeks?|महीने|साल))",
    re.IGNORECASE,
)


def _amounts(text: str, default_unit: int) -> list[tuple[float, bool]]:
    """Find money amounts. Returns [(value_in_rupees, had_explicit_unit)]."""
    # Numbers that describe the property or a time are not money: "2BHK", "3 bedroom", "1200 sq ft", "3 months".
    text = _NOT_MONEY.sub(" ", text)
    tokens = _TOKEN.findall(text.replace("₹", " ").replace("rs.", " ").replace("Rs.", " "))
    out: list[tuple[float, bool]] = []
    i = 0
    while i < len(tokens):
        num = _to_number(tokens[i])
        if num is None or tokens[i].lower() in {"a", "an"} and not (
            i + 1 < len(tokens) and tokens[i + 1].lower() in UNIT_WORDS
        ):
            i += 1
            continue
        # "half a crore" / "dedh crore"
        j = i + 1
        if num == 0.5 and j < len(tokens) and tokens[j].lower() in {"a", "an"}:
            j += 1
        unit = None
        if j < len(tokens):
            unit = UNIT_WORDS.get(tokens[j].lower())
        if unit:
            out.append((num * unit, True))
            i = j + 1
            continue
        if num >= 10_000:
            out.append((num, True))  # a raw rupee amount like 5000000
        elif num >= 1 and num < 1000 and default_unit:
            out.append((num * default_unit, False))
        i += 1
    # An amount with a unit ("50 lakh") outranks bare numbers elsewhere in the sentence.
    if any(explicit for _, explicit in out) and len(out) > 2:
        out = [a for a in out if a[1]]
    # A shared trailing unit: "50 to 60 lakh" -> both values take the unit.
    if len(out) == 2 and out[1][1] and not out[0][1]:
        unit = _unit_of(text)
        if unit:
            out[0] = (out[0][0] / default_unit * unit, True)
    return out


def _unit_of(text: str) -> int | None:
    for tok in reversed(_TOKEN.findall(text.lower())):
        if tok in UNIT_WORDS:
            return UNIT_WORDS[tok]
    return None


def parse_budget(text: str, default_unit: int = LAKH) -> tuple[int | None, int | None]:
    """Return (min, max) in rupees. Bare small numbers ("around 80") assume lakh, which is
    the normal unit for property budgets in India; pass default_unit=0 to disable."""
    if not text:
        return None, None
    # "within 3 months" is about time, not a budget ceiling: drop time phrases before reading hints.
    lower = _NOT_MONEY.sub(" ", re.sub(_TIME_LEAD, " ", text.lower()))
    amounts = _amounts(text, default_unit)
    if not amounts:
        return None, None
    values = sorted(int(round(v)) for v, _ in amounts[:2])
    if len(values) == 2 and values[0] != values[1]:
        return values[0], values[1]
    value = values[0]
    if any(h in lower for h in _UPPER_HINTS):
        return None, value
    if any(h in lower for h in _LOWER_HINTS):
        return value, None
    if any(h in lower for h in ("around", "about", "approx", "roughly", "lagbhag", "kareeb", "करीब", "लगभग")):
        return int(value * 0.9), int(value * 1.1)
    return value, value


def format_inr(amount: int | None) -> str:
    if amount is None:
        return "?"
    if amount >= CRORE:
        return f"₹{amount / CRORE:g} crore"
    if amount >= LAKH:
        return f"₹{amount / LAKH:g} lakh"
    return f"₹{amount:,}"


def format_budget(bmin: int | None, bmax: int | None) -> str | None:
    if bmin is None and bmax is None:
        return None
    if bmin is None:
        return f"up to {format_inr(bmax)}"
    if bmax is None:
        return f"from {format_inr(bmin)}"
    if bmin == bmax:
        return format_inr(bmin)
    return f"{format_inr(bmin)} - {format_inr(bmax)}"


# --- Interest level ---------------------------------------------------------------------------

_HIGH = ("very interested", "definitely", "urgent", "asap", "immediately", "ready to buy", "book",
         "zaroor", "pakka", "jaldi", "bahut interested", "turant", "ज़रूर", "जल्दी", "this month")
_LOW = ("not interested", "just looking", "just browsing", "maybe later", "no plans", "not now",
        "nahi chahiye", "abhi nahi", "dekhenge", "not sure", "sirf dekh", "नहीं चाहिए", "बाद में")
_MEDIUM = ("interested", "thinking", "considering", "soch", "planning", "exploring", "dekh rahe")


def parse_interest(text: str) -> str | None:
    lower = (text or "").lower()
    if any(k in lower for k in _LOW):
        return "low"
    if any(k in lower for k in _HIGH):
        return "high"
    if any(k in lower for k in _MEDIUM):
        return "medium"
    if lower.strip() in {"high", "medium", "low"}:
        return lower.strip()
    return None


# --- Timeline -----------------------------------------------------------------------------------

def parse_timeline_months(text: str) -> int | None:
    lower = (text or "").lower()
    if any(k in lower for k in ("immediately", "asap", "right away", "turant", "abhi", "this month", "is mahine")):
        return 1
    if any(k in lower for k in ("next month", "agle mahine")):
        return 1
    if any(k in lower for k in ("next year", "agle saal")):
        return 12
    m = re.search(r"([\w.ऀ-ॿ]+)\s*(months?|mahine|mahina|महीने|महीना|years?|saal|साल|weeks?|hafte)", lower)
    if not m:
        return None
    n = _to_number(m.group(1))
    if n is None:
        return None
    unit = m.group(2)
    if unit.startswith(("year", "saal", "साल")):
        return max(1, int(round(n * 12)))
    if unit.startswith(("week", "hafte")):
        return max(1, int(round(n / 4)))
    return max(1, int(round(n)))


# --- Callback time ----------------------------------------------------------------------------

_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "somvar": 0, "mangalvar": 1, "budhvar": 2, "guruvar": 3, "shukravar": 4, "shanivar": 5, "ravivar": 6,
}
_PARTS = {  # default hour for a part of the day
    "morning": 10, "subah": 10, "सुबह": 10, "afternoon": 14, "dopahar": 14, "दोपहर": 14,
    "evening": 18, "shaam": 18, "sham": 18, "शाम": 18, "night": 20, "raat": 20, "रात": 20,
}


def parse_callback_time(text: str, now: datetime, tz: str = "Asia/Kolkata") -> datetime | None:
    """Parse phrases like 'tomorrow 5pm', 'kal shaam 5 baje', 'Monday morning', 'in 2 hours'.
    `now` must be timezone-aware. Returns an aware datetime or None."""
    if not text:
        return None
    zone = ZoneInfo(tz)
    local_now = now.astimezone(zone)
    lower = text.lower()

    m = re.search(r"in\s+(\d+|an?|one|two|three)\s*(hours?|hrs?|minutes?|mins?)", lower) or re.search(
        r"(\d+|ek|do|teen)\s*(ghante|ghanta)\s*(mein|baad)", lower
    )
    if m:
        n = _to_number(m.group(1)) or 1
        unit = m.group(2)
        delta = timedelta(minutes=n) if unit.startswith("min") else timedelta(hours=n)
        return (local_now + delta).replace(second=0, microsecond=0)

    day = None
    if any(k in lower for k in ("day after tomorrow", "parso", "परसों")):
        day = local_now.date() + timedelta(days=2)
    elif any(k in lower for k in ("tomorrow", "tmrw", "kal", "कल")):
        # "kal" means both yesterday and tomorrow; for a callback it is always tomorrow.
        day = local_now.date() + timedelta(days=1)
    elif any(k in lower for k in ("today", "tonight", "aaj", "आज")):
        day = local_now.date()
    else:
        for name, idx in _WEEKDAYS.items():
            if re.search(rf"\b{name}\b", lower):
                ahead = (idx - local_now.weekday()) % 7 or 7
                day = local_now.date() + timedelta(days=ahead)
                break

    hour = minute = None
    tm = re.search(r"\b(\d{1,2})(?::|\.)?(\d{2})?\s*(am|pm|a\.m\.|p\.m\.)", lower)
    if tm:
        hour = int(tm.group(1)) % 12 + (12 if tm.group(3).startswith("p") else 0)
        minute = int(tm.group(2) or 0)
    else:
        tm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(baje|baja|बजे|o'?clock)", lower) or re.search(
            r"\bat\s+(\d{1,2})(?::(\d{2}))?\b", lower
        )
        if tm:
            hour = int(tm.group(1))
            minute = int(tm.group(2) or 0)
    part_hour = next((h for k, h in _PARTS.items() if k in lower), None)
    if hour is not None and hour < 12 and part_hour is not None and part_hour >= 14:
        hour += 12  # "shaam 5 baje" -> 17:00
    elif hour is not None and hour < 8 and part_hour is None and not (tm and tm.lastindex and "am" in lower):
        hour += 12  # "at 5" for a business callback almost always means 5pm
    if hour is None:
        hour = part_hour

    if day is None and hour is None:
        return None
    if day is None:
        day = local_now.date()
        if hour is not None and hour <= local_now.hour:
            day += timedelta(days=1)
    if hour is None:
        hour = 11
    return datetime(day.year, day.month, day.day, hour, minute or 0, tzinfo=zone)


# --- Name -----------------------------------------------------------------------------------------

_NAME_PATTERNS = [
    re.compile(r"(?i:\b(?:my name is|this is|i am|i'm|call me|naam hai|name's)\s+)([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)"),
    re.compile(r"\b(?:mera naam|my naam|naam)\s+(?!hai\b)([A-Za-z]+(?:\s+(?!hai\b|he\b)[A-Za-z]+)?)\s+(?:hai|he)\b", re.I),
    re.compile(r"(?:मेरा नाम)\s+([\u0900-\u097F]+)"),
]
_NOT_NAMES = {"interested", "looking", "not", "sorry", "fine", "good", "here", "busy", "calling", "just"}


def parse_name(text: str) -> str | None:
    for pat in _NAME_PATTERNS:
        m = pat.search(text or "")
        if m:
            name = m.group(1).strip()
            if name.split()[0].lower() in _NOT_NAMES:
                continue
            return " ".join(w.capitalize() if w.isascii() else w for w in name.split())
    return None


# --- Requirement --------------------------------------------------------------------------------

_REQ = re.compile(
    r"\b(\d)\s*-?\s*(bhk|bed(?:room)?s?)\b|\b(villa|plot|studio|penthouse|row\s?house|office|shop|duplex)\b",
    re.I,
)
# Spoken form -> canonical name. Latin forms match whole words; Devanagari forms match anywhere
# (Hindi postpositions like "में" follow the city as a separate word, but \b is unreliable there).
_LOCATIONS: dict[str, str] = {
    "navi mumbai": "Navi Mumbai", "mumbai": "Mumbai", "bombay": "Mumbai", "pune": "Pune", "thane": "Thane",
    "bengaluru": "Bengaluru", "bangalore": "Bengaluru", "delhi": "Delhi", "dilli": "Delhi", "new delhi": "Delhi",
    "noida": "Noida", "gurgaon": "Gurugram", "gurugram": "Gurugram", "hyderabad": "Hyderabad",
    "chennai": "Chennai", "kolkata": "Kolkata", "ahmedabad": "Ahmedabad", "jaipur": "Jaipur", "lucknow": "Lucknow",
    "hinjewadi": "Hinjewadi", "baner": "Baner", "wakad": "Wakad", "kharadi": "Kharadi", "hadapsar": "Hadapsar",
    "whitefield": "Whitefield", "andheri": "Andheri", "powai": "Powai",
    "मुंबई": "Mumbai", "पुणे": "Pune", "दिल्ली": "Delhi", "नोएडा": "Noida", "गुड़गांव": "Gurugram",
    "गुरुग्राम": "Gurugram", "बेंगलुरु": "Bengaluru", "बैंगलोर": "Bengaluru", "हैदराबाद": "Hyderabad",
    "चेन्नई": "Chennai", "कोलकाता": "Kolkata", "अहमदाबाद": "Ahmedabad", "जयपुर": "Jaipur", "लखनऊ": "Lucknow",
    "ठाणे": "Thane",
}


def parse_requirement(text: str) -> str | None:
    m = _REQ.search(text or "")
    if not m:
        return None
    if m.group(1):
        return f"{m.group(1)}BHK"
    return m.group(3).title()


def parse_location(text: str) -> str | None:
    lower = (text or "").lower()
    for spoken, name in _LOCATIONS.items():  # longer names first where it matters (navi mumbai)
        if spoken.isascii():
            if re.search(rf"\b{re.escape(spoken)}\b", lower):
                return name
        elif spoken in lower:
            return name
    return None
