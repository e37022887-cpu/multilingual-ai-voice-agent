from datetime import UTC, datetime

from app.agent.brain import FieldUpdate
from app.agent.clarification import LeadState, apply_updates

NOW = datetime(2026, 12, 13, 6, 0, tzinfo=UTC)
L = 100_000


def run(state, pending, *updates, max_asks=2):
    return apply_updates(state, pending, list(updates), now=NOW, tz="Asia/Kolkata", max_asks=max_asks)


def budget(value, ctype, lo=0, hi=0):
    return FieldUpdate(field="budget", value=value, change_type=ctype, budget_min_inr=lo, budget_max_inr=hi)


def test_initial_values_are_applied():
    s, p = LeadState(), {}
    ch = run(s, p, budget("50 lakh", "initial"), FieldUpdate(field="requirement", value="2BHK"))
    assert (s.budget_min, s.budget_max, s.requirement) == (50 * L, 50 * L, "2BHK")
    assert [c.change_type for c in ch] == ["initial", "initial"]


def test_clear_update_replaces_value_and_logs_old_new():
    s, p = LeadState(requirement="2BHK"), {}
    ch = run(s, p, FieldUpdate(field="requirement", value="3BHK", change_type="update"))
    assert s.requirement == "3BHK"
    assert (ch[0].old, ch[0].new, ch[0].change_type) == ("2BHK", "3BHK", "update")


def test_contradiction_keeps_old_value_until_resolved():
    s, p = LeadState(budget_min=50 * L, budget_max=50 * L), {}
    ch = run(s, p, budget("around 80", "contradiction", 72 * L, 88 * L))
    assert s.budget_max == 50 * L, "old value must be kept"
    assert "budget" in p and ch[0].change_type == "contradiction" and not ch[0].resolved
    ch = run(s, p, budget("80 lakh", "correction", 80 * L, 80 * L))
    assert s.budget_max == 80 * L and p == {}
    assert ch[0].change_type == "correction" and ch[0].resolved


def test_dodged_clarification_settles_on_latest_value_as_unconfirmed():
    s, p = LeadState(budget_min=50 * L, budget_max=50 * L), {}
    run(s, p, budget("80 lakh", "contradiction", 80 * L, 80 * L))
    run(s, p)  # customer talks about something else
    assert "budget" in p and p["budget"].asks == 2
    ch = run(s, p)
    assert p == {} and s.budget_max == 80 * L
    assert s.unconfirmed_fields == ["budget"]
    assert ch[0].change_type == "unconfirmed"


def test_same_value_is_not_logged_and_name_is_never_a_contradiction():
    s, p = LeadState(name="Rahul", requirement="2BHK"), {}
    assert run(s, p, FieldUpdate(field="requirement", value="2bhk", change_type="contradiction")) == []
    ch = run(s, p, FieldUpdate(field="name", value="Rohit", change_type="contradiction"))
    assert s.name == "Rohit" and ch[0].change_type == "correction"


def test_unusable_values_are_ignored():
    s, p = LeadState(), {}
    assert run(s, p, budget("not sure", "initial"), FieldUpdate(field="timeline", value="soon")) == []
    assert s.budget_min is None and s.timeline_months is None


def test_callback_time_from_iso_or_text():
    s, p = LeadState(), {}
    run(s, p, FieldUpdate(field="preferred_callback_time", value="kal shaam 5 baje"))
    assert s.preferred_callback_time.isoformat() == "2026-12-14T17:00:00+05:30"
    s2 = LeadState()
    run(s2, {}, FieldUpdate(field="preferred_callback_time", value="x", callback_time_iso="2026-12-20T10:00:00+05:30"))
    assert s2.preferred_callback_time.day == 20
