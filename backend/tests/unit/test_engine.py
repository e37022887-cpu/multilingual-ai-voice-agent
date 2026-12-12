from app.qualification.engine import evaluate, load_default_rules, validate_rules

RULES = load_default_rules()


def facts(**kw):
    base = {"name": None, "requirement": None, "location": None, "budget": None, "interest_level": None,
            "preferred_callback_time": None, "timeline_months": None, "intent": None}
    return base | kw


def test_default_rules_are_valid():
    assert validate_rules(RULES) == []


def test_hot_lead_is_qualified():
    r = evaluate(facts(name="Rahul", requirement="2BHK", budget={"min": 5e6, "max": 6e6}, interest_level="high",
                       timeline_months=2, preferred_callback_time="2026-12-14T17:00"), RULES)
    assert r.tier == "HOT" and r.status == "qualified"
    assert r.score == 90 == r.max_score
    assert r.missing_fields == []


def test_threshold_rules_stack_and_equality_rules_exclude():
    r = evaluate(facts(budget={"min": 6e6, "max": 6e6}, interest_level="medium"), RULES)
    assert r.score == 10 + 15 + 15


def test_missing_required_fields_block_qualified_status():
    r = evaluate(facts(budget={"min": 9e6, "max": 9e6}, interest_level="high", timeline_months=1,
                       preferred_callback_time="x"), RULES)
    assert r.tier == "HOT"
    assert r.status == "pending"
    assert set(r.missing_fields) == {"name", "requirement"}


def test_disqualifiers():
    assert evaluate(facts(intent="not_interested"), RULES).disqualified_reason == "NOT_INTERESTED"
    r = evaluate(facts(name="A", budget={"min": 1e6, "max": 1e6}), RULES)
    assert r.status == "disqualified" and r.disqualified_reason == "BUDGET_TOO_LOW"


def test_unknown_values_never_match_comparisons():
    r = evaluate(facts(), RULES)
    assert r.status == "unqualified" and r.score == 0
    assert r.open_opportunities[0] == {"field": "interest_level", "points": 30}


def test_validate_rules_reports_problems():
    bad = {"name": "", "scoring": [{"field": "x", "op": "gt"}], "disqualifiers": [{"field": "y", "op": "eq", "value": 1}], "tiers": []}
    errors = validate_rules(bad)
    assert any("'name'" in e for e in errors)
    assert any("needs a 'value'" in e for e in errors)
    assert any("points" in e for e in errors)
    assert any("reason" in e for e in errors)
    assert any("tiers" in e for e in errors)


def test_operators():
    rules = {"name": "t", "tiers": [{"min_score": 0, "label": "X", "status": "s"}], "scoring": [
        {"field": "location", "op": "in", "value": ["Pune", "Mumbai"], "points": 1},
        {"field": "requirement", "op": "contains", "value": "bhk", "points": 2},
        {"field": "interest_level", "op": "neq", "value": "low", "points": 4},
        {"field": "email", "op": "missing", "points": 8},
    ]}
    assert evaluate({"location": "pune", "requirement": "3BHK", "interest_level": "high"}, rules).score == 15
