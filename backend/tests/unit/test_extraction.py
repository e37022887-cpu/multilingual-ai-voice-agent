from datetime import UTC, datetime

import pytest

from app.agent.brain import ReplyStreamExtractor
from app.agent.extraction import (
    format_budget,
    parse_budget,
    parse_callback_time,
    parse_interest,
    parse_name,
    parse_requirement,
    parse_timeline_months,
)
from app.agent.language import LanguageTracker, detect_language

L, CR = 100_000, 10_000_000
NOW = datetime(2026, 12, 13, 6, 0, tzinfo=UTC)  # Sunday 11:30 IST


@pytest.mark.parametrize("text,expected", [
    ("50 lakh", (50 * L, 50 * L)),
    ("pachaas lakh", (50 * L, 50 * L)),
    ("पचास लाख", (50 * L, 50 * L)),
    ("1.2 cr", (12 * L * 10, 12 * L * 10)),
    ("half a crore", (50 * L, 50 * L)),
    ("dedh crore", (150 * L, 150 * L)),
    ("50 to 60 lakh", (50 * L, 60 * L)),
    ("between 40 and 50 lakh", (40 * L, 50 * L)),
    ("under 60 lakhs", (None, 60 * L)),
    ("Rs 5000000", (50 * L, 50 * L)),
    ("my budget is 75L", (75 * L, 75 * L)),
    ("around 80", (72 * L, 88 * L)),
    ("no idea", (None, None)),
])
def test_parse_budget(text, expected):
    assert parse_budget(text) == expected


def test_format_budget():
    assert format_budget(50 * L, 60 * L) == "₹50 lakh - ₹60 lakh"
    assert format_budget(None, 2 * CR) == "up to ₹2 crore"


@pytest.mark.parametrize("text,iso", [
    ("tomorrow 5pm", "2026-12-14T17:00:00+05:30"),
    ("kal shaam 5 baje", "2026-12-14T17:00:00+05:30"),
    ("कल शाम 6 बजे", "2026-12-14T18:00:00+05:30"),
    ("Monday morning", "2026-12-14T10:00:00+05:30"),
    ("today at 4", "2026-12-13T16:00:00+05:30"),
    ("call me at 11am friday", "2026-12-18T11:00:00+05:30"),
    ("in 2 hours", "2026-12-13T13:30:00+05:30"),
])
def test_parse_callback_time(text, iso):
    assert parse_callback_time(text, NOW).isoformat() == iso


def test_parse_callback_time_none():
    assert parse_callback_time("whenever", NOW) is None


@pytest.mark.parametrize("text,months", [
    ("in 3 months", 3), ("teen mahine mein", 3), ("next year", 12), ("immediately", 1), ("2 saal", 24), ("soon", None),
])
def test_parse_timeline(text, months):
    assert parse_timeline_months(text) == months


@pytest.mark.parametrize("text,name", [
    ("My name is Rahul Sharma", "Rahul Sharma"),
    ("Hi, I am Neha.", "Neha"),
    ("mera naam Amit hai", "Amit"),
    ("मेरा नाम सुरेश है", "सुरेश"),
    ("I am looking for a flat", None),
])
def test_parse_name(text, name):
    assert parse_name(text) == name


def test_parse_requirement_and_interest():
    assert parse_requirement("mujhe 3 bhk chahiye") == "3BHK"
    assert parse_requirement("a villa please") == "Villa"
    assert parse_interest("not interested") == "low"
    assert parse_interest("very interested, ASAP") == "high"


@pytest.mark.parametrize("text,lang", [
    ("I want a 2BHK in Pune", "en"),
    ("budget is around 50 lakh", "en"),
    ("mujhe 3 bhk chahiye Pune mein", "hinglish"),
    ("Main Pune mein 2BHK dhoond raha hoon", "hinglish"),
    ("मुझे पुणे में फ्लैट चाहिए", "hi"),
])
def test_detect_language(text, lang):
    assert detect_language(text) == lang


def test_language_tracker_is_sticky_for_single_words():
    t = LanguageTracker("en")
    assert not t.observe("hinglish", "accha")  # one word: no switch
    assert t.observe("hinglish", "haan ji wahi chahiye")
    assert t.current == "hinglish" and t.switches == 1
    assert t.observe("hi", "हाँ")  # Devanagari counts even when short
    assert not t.observe("en", "budget 60 lakh")  # short neutral answer keeps Hindi
    assert t.observe("en", "Can we continue in English please")


def test_reply_stream_extractor_handles_split_escapes():
    raw = '{"reply": "Hello \\"Rahul\\", \\u0928\\u092e\\u0938\\u094d\\u0924\\u0947!\\nOk", "reply_romanized": "x"}'
    ex = ReplyStreamExtractor()
    pieces = [ex.feed(raw[i : i + 3]) for i in range(0, len(raw), 3)]
    assert "".join(pieces) == 'Hello "Rahul", नमस्ते!\nOk'
    assert ex.done


def test_reply_stream_extractor_ignores_reply_romanized():
    ex = ReplyStreamExtractor()
    ex.feed('{"reply_romanized": "nope", "reply": "yes"}')
    assert ex.text == "yes"


def test_parse_location_covers_more_cities_and_hindi_script():
    from app.agent.extraction import parse_location

    assert parse_location("मुझे दिल्ली में 2BHK फ्लैट चाहिए") == "Delhi"
    assert parse_location("dilli mein ghar chahiye") == "Delhi"
    assert parse_location("a flat in Navi Mumbai") == "Navi Mumbai"
    assert parse_location("Looking in Bangalore") == "Bengaluru"
    assert parse_location("हैदराबाद") == "Hyderabad"
    assert parse_location("anywhere is fine") is None


def test_male_persona_uses_masculine_hindi():
    from app.agent.persona import genderize

    assert genderize("main Arjun bol rahi hoon. Main aapki kya help kar sakti hoon?", "male") == (
        "main Arjun bol raha hoon. Main aapki kya help kar sakta hoon?"
    )
    assert genderize("मैं अर्जुन बोल रही हूँ, यह कॉल रिकॉर्ड की जा सकती है", "male") == (
        "मैं अर्जुन बोल रहा हूँ, यह कॉल रिकॉर्ड की जा सकती है"  # the call is feminine: unchanged
    )
    assert genderize("main bol rahi hoon", "female") == "main bol rahi hoon"


def test_budget_ignores_property_size_and_time_numbers():
    from app.agent.extraction import parse_budget

    assert parse_budget("I am Vikas, 2BHK in Pune, budget 50 lakh") == (5_000_000, 5_000_000)
    assert parse_budget("3 bedroom, 1200 sq ft, 80 lakh") == (8_000_000, 8_000_000)
    assert parse_budget("budget 2 crore within 3 months") == (20_000_000, 20_000_000)
    assert parse_budget("call at 5 pm, budget 70 lakh") == (7_000_000, 7_000_000)
    assert parse_budget("under 1 crore") == (None, 10_000_000)
    assert parse_budget("2BHK") == (None, None)
