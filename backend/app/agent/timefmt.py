"""Saying dates and times the way a person would on a call, and checking callback times.

"Mon 14 Dec, 05:00 PM" reads fine on a screen but sounds robotic when spoken. On a call we say
"tomorrow, Monday the 14th, at 5 PM" or "kal, Monday 14 December ko, shaam 5 baje".
"""

from __future__ import annotations

from datetime import datetime

WEEKDAY_HI = ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]
MONTH_HI = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]
_PART = {  # (en, hinglish, hi) by hour
    "morning": ("in the morning", "subah", "सुबह"),
    "afternoon": ("in the afternoon", "dopahar", "दोपहर"),
    "evening": ("in the evening", "shaam", "शाम"),
    "night": ("at night", "raat", "रात"),
}


def _part(h: int) -> str:
    return "morning" if 4 <= h < 12 else "afternoon" if h < 16 else "evening" if h < 20 else "night"


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def clock_en(dt: datetime) -> str:
    h = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    if dt.hour == 12 and dt.minute == 0:
        return "12 noon"
    return f"{h} {ampm}" if dt.minute == 0 else f"{h}:{dt.minute:02d} {ampm}"


def clock_hi(dt: datetime, devanagari: bool) -> str:
    h, m = dt.hour % 12 or 12, dt.minute
    baje = "बजे" if devanagari else "baje"
    if m == 0:
        return f"{h} {baje}"
    if m == 30 and h == 1:
        return "डेढ़ बजे" if devanagari else "dedh baje"
    if m == 30 and h == 2:
        return "ढाई बजे" if devanagari else "dhai baje"
    if m == 30:
        return f"{'साढ़े' if devanagari else 'saadhe'} {h} {baje}"
    if m == 15:
        return f"{'सवा' if devanagari else 'sawa'} {h} {baje}"
    if m == 45:
        return f"{'पौने' if devanagari else 'paune'} {h % 12 + 1} {baje}"
    return f"{h}:{m:02d} {baje}"


def spoken_when(dt: datetime, now: datetime, lang: str) -> str:
    """A callback time as it should be said aloud, relative to `now` (both timezone-aware)."""
    dt = dt.astimezone(now.tzinfo)
    days = (dt.date() - now.date()).days
    wd, wd_hi = dt.strftime("%A"), WEEKDAY_HI[dt.weekday()]
    month, month_hi = dt.strftime("%B"), MONTH_HI[dt.month - 1]
    part = _PART[_part(dt.hour)]
    if lang == "hi":
        when = clock_hi(dt, True)
        t = f"{part[2]} {when}"
        if days == 0:
            return f"आज {t}"
        if days == 1:
            return f"कल, {wd_hi} {dt.day} {month_hi} को, {t}"
        return f"{wd_hi}, {dt.day} {month_hi} को {t}"
    if lang == "hinglish":
        t = f"{part[1]} {clock_hi(dt, False)}"
        if days == 0:
            return f"aaj {t}"
        if days == 1:
            return f"kal, {wd} {dt.day} {month} ko, {t}"
        return f"{wd}, {dt.day} {month} ko {t}"
    t = clock_en(dt)
    if days == 0:
        return f"today at {t}"
    if days == 1:
        return f"tomorrow, {wd} the {_ordinal(dt.day)}, at {t}"
    if days < 7:
        return f"this {wd}, the {_ordinal(dt.day)}, at {t}"
    return f"on {wd}, {dt.day} {month}, at {t}"


def written_when(dt: datetime) -> str:
    """For screens and notes: 'Mon 14 Dec 2026, 5 PM'."""
    return f"{dt.strftime('%a')} {dt.day} {dt.strftime('%b %Y')}, {clock_en(dt)}"


def callback_problem(dt: datetime, now: datetime, start_hour: int, end_hour: int) -> str | None:
    """'past' or 'hours' if the callback time can't be accepted, else None."""
    local = dt.astimezone(now.tzinfo)
    if local < now:
        return "past"
    minutes = local.hour * 60 + local.minute
    if not (start_hour * 60 <= minutes <= end_hour * 60):
        return "hours"
    return None
