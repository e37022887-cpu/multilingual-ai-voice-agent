"""Configurable lead qualification.

A rule set is plain JSON (see default_rules.json). `evaluate()` is a pure function so it is
easy to test and to dry-run from the dashboard.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_RULES_PATH = Path(__file__).with_name("default_rules.json")

OPERATORS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "contains", "exists", "missing"}
VALUELESS_OPS = {"exists", "missing"}


def load_default_rules() -> dict[str, Any]:
    return json.loads(DEFAULT_RULES_PATH.read_text(encoding="utf-8"))


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def get_path(facts: dict[str, Any], path: str) -> Any:
    """Read 'budget.max' style paths from nested dicts. Missing -> None."""
    cur: Any = facts
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _compare(actual: Any, op: str, expected: Any) -> bool:
    if op == "exists":
        return not _is_empty(actual)
    if op == "missing":
        return _is_empty(actual)
    if _is_empty(actual):
        # Comparisons against unknown values never match: an unknown budget is not "too low".
        return False
    if isinstance(actual, str) and isinstance(expected, str):
        actual, expected = actual.lower(), expected.lower()
    try:
        if op == "eq":
            return actual == expected
        if op == "neq":
            return actual != expected
        if op == "gt":
            return actual > expected
        if op == "gte":
            return actual >= expected
        if op == "lt":
            return actual < expected
        if op == "lte":
            return actual <= expected
        if op == "in":
            options = [e.lower() if isinstance(e, str) else e for e in expected]
            return actual in options
        if op == "contains":
            return str(expected).lower() in str(actual).lower()
    except TypeError:
        return False
    raise ValueError(f"unknown operator {op!r}")


def validate_rules(rules: dict[str, Any]) -> list[str]:
    """Return a list of human-readable problems. Empty list = valid."""
    errors: list[str] = []
    if not isinstance(rules, dict):
        return ["rule set must be a JSON object"]
    if not rules.get("name"):
        errors.append("'name' is required")
    for section in ("disqualifiers", "scoring"):
        items = rules.get(section, [])
        if not isinstance(items, list):
            errors.append(f"'{section}' must be a list")
            continue
        for i, rule in enumerate(items):
            where = f"{section}[{i}]"
            if not isinstance(rule, dict):
                errors.append(f"{where} must be an object")
                continue
            if not rule.get("field"):
                errors.append(f"{where}: 'field' is required")
            op = rule.get("op")
            if op not in OPERATORS:
                errors.append(f"{where}: op must be one of {sorted(OPERATORS)}")
            elif op not in VALUELESS_OPS and "value" not in rule:
                errors.append(f"{where}: op '{op}' needs a 'value'")
            if op == "in" and not isinstance(rule.get("value"), list):
                errors.append(f"{where}: op 'in' needs a list value")
            if section == "scoring" and not isinstance(rule.get("points"), (int, float)):
                errors.append(f"{where}: 'points' must be a number")
            if section == "disqualifiers" and not rule.get("reason"):
                errors.append(f"{where}: 'reason' is required")
    tiers = rules.get("tiers")
    if not isinstance(tiers, list) or not tiers:
        errors.append("'tiers' must be a non-empty list")
    else:
        for i, tier in enumerate(tiers):
            if not isinstance(tier, dict) or not isinstance(tier.get("min_score"), (int, float)):
                errors.append(f"tiers[{i}]: 'min_score' must be a number")
            elif not tier.get("label") or not tier.get("status"):
                errors.append(f"tiers[{i}]: 'label' and 'status' are required")
    req = rules.get("required_fields", [])
    if not isinstance(req, list) or not all(isinstance(f, str) for f in req):
        errors.append("'required_fields' must be a list of field names")
    return errors


@dataclass
class QualificationResult:
    score: int
    max_score: int
    tier: str
    status: str  # qualified | nurture | unqualified | disqualified | pending
    matched_rules: list[dict[str, Any]] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    disqualified_reason: str | None = None
    # Scoring fields not known yet, ordered by how many points they could add. The agent
    # uses this to decide which question is worth asking next.
    open_opportunities: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate(facts: dict[str, Any], rules: dict[str, Any]) -> QualificationResult:
    """Score a lead.

    `facts` keys: name, requirement, location, budget{min,max}, interest_level,
    preferred_callback_time, timeline_months, intent.
    """
    scoring = rules.get("scoring", [])
    max_score = int(_max_possible(scoring))

    missing = [f for f in rules.get("required_fields", []) if _is_empty(get_path(facts, f))]

    for rule in rules.get("disqualifiers", []):
        if _compare(get_path(facts, rule["field"]), rule["op"], rule.get("value")):
            return QualificationResult(
                score=0,
                max_score=max_score,
                tier="DISQUALIFIED",
                status="disqualified",
                matched_rules=[{**rule, "kind": "disqualifier"}],
                missing_fields=missing,
                disqualified_reason=rule["reason"],
            )

    score = 0.0
    matched: list[dict[str, Any]] = []
    opportunities: dict[str, float] = {}
    for rule in scoring:
        actual = get_path(facts, rule["field"])
        if _compare(actual, rule["op"], rule.get("value")):
            score += rule["points"]
            matched.append({**rule, "kind": "score"})
        elif _is_empty(actual) and rule["points"] > 0:
            top = rule["field"].split(".")[0]
            opportunities[top] = max(opportunities.get(top, 0), rule["points"])

    tiers = sorted(rules.get("tiers", []), key=lambda t: t["min_score"], reverse=True)
    tier = next((t for t in tiers if score >= t["min_score"]), {"label": "COLD", "status": "unqualified"})
    status = tier["status"]
    if missing and status == "qualified":
        # Can't call a lead qualified while required information is missing.
        status = "pending"

    return QualificationResult(
        score=int(score),
        max_score=max_score,
        tier=tier["label"],
        status=status,
        matched_rules=matched,
        missing_fields=missing,
        open_opportunities=[
            {"field": f, "points": p} for f, p in sorted(opportunities.items(), key=lambda kv: -kv[1])
        ],
    )


def _max_possible(scoring: list[dict[str, Any]]) -> float:
    """Best achievable score. Equality rules on one field exclude each other (interest high vs
    medium), so take the best of them; threshold rules stack (>= 25L and >= 50L both match)."""
    by_field: dict[str, list[dict[str, Any]]] = {}
    for rule in scoring:
        by_field.setdefault(rule.get("field", ""), []).append(rule)
    total = 0.0
    for rules in by_field.values():
        points = [max(r.get("points", 0), 0) for r in rules]
        if all(r.get("op") in {"eq", "in"} for r in rules):
            total += max(points)
        else:
            total += sum(points)
    return total
