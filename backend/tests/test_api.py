"""End-to-end conversations through the REST text API, using the offline mock brain."""

from __future__ import annotations

from app.agent.brain import BrainError


def changes(turn: dict) -> list[tuple[str, str]]:
    return [(c["field"], c["change_type"]) for c in turn["field_changes"]]


def test_health(client):
    assert client.get("/health").json()["brain"] == "mock"


def test_happy_path_english_qualified(conv):
    c = conv(customer_phone="+911111111111")
    assert "Horizon Realty" in c.greeting
    c.say("Hi, my name is Rahul Sharma")
    c.say("I want a 2BHK in Pune")
    c.say("My budget is 60 lakh")
    c.say("within 3 months")
    c.say("very interested, want to visit soon")
    last = c.say("tomorrow 5pm works")
    assert last["ended"] and last["next_action"] == "schedule_callback"
    assert last["outcome"] == "qualified" and last["status"] == "completed"
    assert last["qualification"]["tier"] == "HOT"
    d = c.detail(wait_for_summary=True)
    assert d["lead"]["requirement"] == "2BHK" and d["lead"]["budget_max"] == 6_000_000
    assert d["customer"]["name"] == "Rahul Sharma"
    assert d["summary"]
    assert d["duration_s"] is not None and d["failure_reason"] is None
    assert [t["speaker"] for t in d["turns"]][:3] == ["agent", "customer", "agent"]


def test_language_switch_mid_call(conv):
    c = conv()
    t1 = c.say("Hello, I am Priyanka")
    assert t1["language"] == "en"
    t2 = c.say("mujhe Pune mein 3 bhk chahiye")
    assert t2["language_switched"] and t2["language"] == "hinglish"
    assert "?" in t2["reply"] and "Aapka" in t2["reply"]  # next question, in Hinglish
    t3 = c.say("मेरा बजट पचास लाख है")
    assert t3["language"] == "hi" and t3["lead"]["budget"] == "₹50 lakh"
    t4 = c.say("Actually let's continue in English, within 2 months")
    assert t4["language"] == "en"
    d = c.detail()
    assert d["language_switches"] >= 3
    assert set(d["languages_used"]) == {"en", "hinglish", "hi"}
    assert any(e["type"] == "language_switch" for e in d["events"])


def test_requirement_change_keeps_context(conv):
    c = conv()
    c.say("I'm Arjun, looking for a 2BHK in Pune")
    c.say("budget 70 lakh")
    t = c.say("Actually, I want a 3BHK instead")
    assert ("requirement", "update") in changes(t)
    assert "3BHK" in t["reply"]
    assert t["lead"]["requirement"] == "3BHK"
    assert t["lead"]["budget"] == "₹70 lakh" and t["lead"]["location"] == "Pune"  # nothing lost
    d = c.detail()
    fc = [f for f in d["field_changes"] if f["field"] == "requirement"]
    assert [(f["old_value"], f["new_value"]) for f in fc] == [(None, "2BHK"), ("2BHK", "3BHK")]
    assert any(e["type"] == "requirement_change" for e in d["events"])


def test_contradiction_is_clarified_then_resolved(conv):
    c = conv()
    c.say("This is Meera. I need a 2BHK in Mumbai")
    c.say("my budget is 50 lakh")
    t = c.say("my budget is 80 lakh")
    assert ("budget", "contradiction") in changes(t)
    assert t["next_action"] == "clarify"
    assert "50 lakh" in t["reply"] and "80" in t["reply"]
    assert t["lead"]["budget"] == "₹50 lakh", "old value kept until confirmed"
    assert t["pending_clarifications"][0]["field"] == "budget"
    t2 = c.say("the second one")
    assert ("budget", "correction") in changes(t2)
    assert t2["lead"]["budget"] == "₹80 lakh" and t2["pending_clarifications"] == []
    events = [e["type"] for e in c.detail()["events"]]
    assert "contradiction" in events and "clarification_resolved" in events


def test_contradiction_dodged_is_marked_unconfirmed(conv):
    c = conv()
    c.say("I am Kabir, want a villa in Pune, budget 2 crore")
    c.say("budget 3 crore")
    c.say("what's the weather like?")
    t = c.say("tell me a joke")
    assert t["lead"]["budget"] == "₹3 crore"
    assert "budget" in t["lead"]["unconfirmed_fields"]
    lead = c.client.get(f"/api/leads/{c.lead_id}").json()
    assert lead["unconfirmed_fields"] == ["budget"]
    assert any(f["change_type"] == "unconfirmed" for f in lead["field_changes"])


def test_off_topic_is_answered_and_redirected(conv):
    c = conv()
    c.say("I am Sana")
    t = c.say("who won the cricket match yesterday?")
    assert t["off_topic"] and t["intent"] == "off_topic"
    assert "property" in t["reply"].lower()  # steered back to the open question
    assert t["lead"]["name"] == "Sana"
    t2 = c.say("I need a 2BHK")
    assert not t2["off_topic"] and t2["lead"]["requirement"] == "2BHK"


def test_repeated_off_topic_ends_politely(conv):
    c = conv()
    for _ in range(5):
        t = c.say("tell me a joke")
        if t["ended"]:
            break
    assert t["ended"] and t["next_action"] == "end_call"


def test_not_interested_is_disqualified(conv):
    c = conv(direction="outbound", customer_phone="+912222222222")
    assert "calling from" in c.greeting
    t = c.say("Sorry, not interested, please don't call again")
    assert t["ended"] and t["outcome"] == "not_interested" and t["failure_reason"] == "UNQUALIFIED"


def test_escalation(conv):
    c = conv()
    c.say("I'm Dev")
    t = c.say("Can I talk to a real person please")
    assert t["ended"] and t["outcome"] == "escalated"


def test_silence_timeout_fails_call(conv):
    c = conv()
    assert not c.silence()["ended"]
    assert not c.silence()["ended"]
    t = c.silence()
    assert t["ended"] and t["failure_reason"] == "SILENCE_TIMEOUT" and t["status"] == "failed"
    d = c.detail()
    assert d["silence_reprompts"] == 2
    assert c.client.post(f"/api/calls/{c.id}/turns", json={"text": "hello?"}).status_code == 409


def test_speaking_resets_silence_counter(conv):
    c = conv()
    c.silence()
    c.silence()
    c.say("sorry, I'm here. I'm Nikhil")
    assert not c.silence()["ended"]


def test_unclear_audio_retries_then_fails(conv):
    c = conv()
    t = c.say("mumble", confidence=0.2)
    assert t["intent"] == "unclear" and "repeat" in t["reply"].lower()
    c.say("...", confidence=0.3)
    t = c.say("hmm", confidence=0.1)
    assert t["ended"] and t["failure_reason"] == "UNCLEAR_AUDIO"
    assert c.detail()["retries"] == 3


def test_barge_in_trims_transcript(conv, client):
    c = conv()
    c.say("I am Tara")
    r = client.post(f"/api/calls/{c.id}/barge-in", json={"heard_text": "Thanks, Tara."})
    assert r.status_code == 204
    c.say("2BHK in Pune")
    d = c.detail()
    agent_turns = [t for t in d["turns"] if t["speaker"] == "agent"]
    interrupted = [t for t in agent_turns if t["interrupted"]]
    assert len(interrupted) == 1 and interrupted[0]["text"] == "Thanks, Tara. …"
    assert d["interruptions"] == 1
    barge = next(e for e in d["events"] if e["type"] == "barge_in")
    assert "What kind of property" in barge["payload"]["full_reply"]


def test_returning_customer_is_remembered(conv, client):
    c1 = conv(customer_phone="+913333333333")
    c1.say("My name is Vikram, I want a 3BHK in Bengaluru")
    c1.say("budget 1.5 crore")
    c1.end()
    c2 = conv(customer_phone="+913333333333")
    assert "Vikram" in c2.greeting and "3BHK" in c2.greeting
    assert c2.lead_id == c1.lead_id
    t = c2.say("yes, within 6 months")
    assert t["lead"]["requirement"] == "3BHK" and t["lead"]["timeline"] == "6 months"
    customer = client.get(f"/api/customers/{c2.detail()['customer_id']}").json()
    assert any(m["kind"] == "call_summary" for m in customer["memories"])


def test_manual_hangup_and_drop(conv):
    c = conv()
    c.say("I'm Ira, 2BHK")
    r = c.end("dropped")
    assert r["status"] == "dropped" and r["failure_reason"] == "DROPPED"
    assert c.client.post(f"/api/calls/{c.id}/end", json={"reason": "hangup"}).status_code == 409


def test_llm_failure_retries_then_fails_gracefully(client, conv):
    calls = {"n": 0}

    class Broken:
        name = "broken"

        async def respond(self, ctx, on_reply=None, *, fallback=False):
            calls["n"] += 1
            raise BrainError("LLM timed out")

        async def summarize(self, transcript, record):
            raise RuntimeError("down")

        async def compress(self, transcript):
            return ""

    client.app.state.brain = Broken()
    c = conv()
    t = c.say("hello, I need a flat")
    assert calls["n"] == 2  # first try + 1 retry (on the fallback model)
    assert t["ended"] and t["failure_reason"] == "LLM_ERROR" and t["filler"]
    d = c.detail(wait_for_summary=True)
    assert d["retries"] == 2 and "unavailable" in d["summary"].lower()


def test_calls_list_filters_and_analytics(conv, client):
    a = conv()
    a.say("not interested")
    b = conv()
    b.silence(), b.silence(), b.silence()
    conv().say("I'm Om")  # still in progress
    page = client.get("/api/calls").json()
    assert page["total"] == 3
    assert client.get("/api/calls", params={"failure_reason": "SILENCE_TIMEOUT"}).json()["total"] == 1
    assert client.get("/api/calls", params={"status": "in_progress"}).json()["total"] == 1
    o = client.get("/api/analytics/overview").json()
    assert o["total_calls"] == 3 and o["in_progress"] == 1
    assert o["failure_reasons"] == {"UNQUALIFIED": 1, "SILENCE_TIMEOUT": 1}
    ts = client.get("/api/analytics/timeseries", params={"days": 2}).json()
    assert len(ts) == 2 and ts[-1]["total"] == 3


def test_rules_crud_and_rescore(conv, client):
    active = client.get("/api/rules/active").json()
    assert active["version"] == 1
    bad = client.post("/api/rules", json={"rules": {"name": "x"}})
    assert bad.status_code == 422
    rules = active["rules"] | {"tiers": [{"min_score": 5, "label": "HOT", "status": "qualified"},
                                          {"min_score": 0, "label": "COLD", "status": "unqualified"}]}
    created = client.post("/api/rules", json={"rules": rules, "activate": True}).json()
    assert created["version"] == 2 and created["is_active"]
    assert len([r for r in client.get("/api/rules").json() if r["is_active"]]) == 1
    dry = client.post("/api/rules/validate", json={"rules": rules, "sample_lead": {"name": "A"}}).json()
    assert dry["valid"] and dry["result"]["tier"] == "HOT"

    c = conv()
    c.say("I am Zoya, 2BHK in Pune, budget 40 lakh")
    lead = client.patch(f"/api/leads/{c.lead_id}", json={"interest_level": "high"}).json()
    assert lead["interest_level"] == "high"
    assert any(f["change_type"] == "manual" for f in lead["field_changes"])
    assert lead["rule_set_id"] == created["id"]


def test_customers_api(client):
    r = client.post("/api/customers", json={"phone": "+914444444444", "name": "Asha", "preferred_language": "hi"})
    assert r.status_code == 201
    assert client.post("/api/customers", json={"phone": "+914444444444"}).status_code == 409
    cid = r.json()["id"]
    assert client.patch(f"/api/customers/{cid}", json={"name": "Asha K"}).json()["name"] == "Asha K"
    assert client.get("/api/customers", params={"q": "asha"}).json()["total"] == 1
    # preferred language drives the greeting
    call = client.post("/api/calls", json={"customer_phone": "+914444444444"}).json()
    assert "धन्यवाद" in call["greeting"]


def test_callback_time_keeps_its_time_zone(client):
    """6 pm India time must come back as 12:30 UTC, not 18:00 UTC (SQLite drops offsets)."""
    from datetime import datetime

    r = client.post("/api/calls", json={"channel": "text", "customer_phone": "+919811111111"})
    cid = r.json()["call_id"]
    detail = client.get(f"/api/calls/{cid}").json()
    lead_id = detail["lead"]["id"]
    r = client.patch(f"/api/leads/{lead_id}", json={"preferred_callback_time": "2026-12-14T18:00:00+05:30"})
    assert r.status_code == 200, r.text
    got = datetime.fromisoformat(r.json()["preferred_callback_time"])
    assert got == datetime.fromisoformat("2026-12-14T12:30:00+00:00")


def test_returning_caller_new_name_and_city_asks_about_the_city(conv):
    """A new name is a correction; a new city is a conflict, and the agent asks about the city."""
    c1 = conv(customer_phone="+914444444444")
    c1.say("Hi, I am Kavya, I want a 2BHK in Pune")
    c1.end()
    c2 = conv(customer_phone="+914444444444")
    t = c2.say("mera naam Rohan hai, mujhe Thane mein 2BHK chahiye")
    assert t["lead"]["name"] == "Rohan"
    assert [p["field"] for p in t["pending_clarifications"]] == ["location"]
    assert "Pune" in t["reply"] and "Thane" in t["reply"] and "Kavya" not in t["reply"]
    t = c2.say("budget 80 lakh")  # the open city question is asked again before anything new
    assert "Pune" in t["reply"] and "Thane" in t["reply"]


def test_offline_summary_shows_a_readable_callback_time(conv):
    c = conv()
    c.say("I'm Meera, I want a 2BHK in Pune, budget 70 lakh")
    c.say("call me tomorrow at 6 pm")
    c.end()
    summary = c.detail(wait_for_summary=True)["summary"]
    assert "PM" in summary and "T18:00" not in summary


def test_male_salesperson_name_voice_and_hindi_grammar(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    from tests.conftest import Conversation, make_settings

    s = make_settings(tmp_path, agent_gender="male")
    assert (s.agent_name, s.sarvam_speaker) == ("Arjun", "shubh")
    assert Settings(_env_file=None).sarvam_speaker == "ishita"
    with TestClient(create_app(s)) as client:
        assert client.get("/health").json()["agent"]["gender"] == "male"
        c = Conversation(client, customer_phone="+915555555555")
        t = c.say("namaste, mujhe ghar chahiye, kya main aapko apna naam bataun? mera naam Kiran hai")
        assert "Arjun" in c.greeting
        assert "rahi hoon" not in c.greeting + t["reply"] and "sakti hoon" not in t["reply"]


def test_interest_is_inferred_from_behaviour_not_asked(conv):
    c = conv(customer_phone="+916666666666")
    c.say("I'm Sameer, looking for a 2BHK in Pune")
    t = c.say("budget is 80 lakh")
    assert "interested" not in t["reply"].lower() and "keen" not in t["reply"].lower()
    t = c.say("within 2 months, can I visit the site this weekend?")
    assert t["lead"]["interest_level"] == "high"  # never said "interested"
    assert "interest" not in t["reply"].lower()  # judged silently, not announced
    assert "site visit" in t["reply"]  # the visit request is acknowledged, not skipped

    c2 = conv(customer_phone="+916666666667")
    c2.say("I'm Tara, a villa in Bengaluru, budget 2 crore")
    t = c2.say("maybe in 2 years, not sure yet")
    assert t["lead"]["interest_level"] == "low"


def test_callback_outside_hours_is_asked_again(conv):
    c = conv(customer_phone="+916666666668")
    c.say("I'm Dev, 3BHK in Mumbai, budget 2 crore, within 3 months")
    t = c.say("call me tomorrow at 11 pm")
    assert t["lead"]["preferred_callback_time"] is None
    assert "between" in t["reply"]
    t = c.say("ok tomorrow at 5 pm then")
    assert t["lead"]["preferred_callback_time"] and "tomorrow" in t["reply"] and "5 PM" in t["reply"]
    assert "05:00" not in t["reply"] and "Mon " not in t["reply"]
