"""Runs every conversation in tests/scenarios/*.json against the real API (offline brain).

Scenario format (see tests/scenarios/README.md):
{
  "title": "...", "covers": ["..."],
  "settings": {...},                      # optional Settings overrides (e.g. agent_gender)
  "calls": [                              # one or more calls; later calls can reuse the phone
    {"create": {"customer_phone": "+91..."},
     "greeting_has": ["..."],
     "steps": [
        {"say": "...", "confidence": 0.9, "expect": {...}},
        {"silence": true, "expect": {...}},
        {"barge_in": "words the caller heard"},
        {"end": "hangup", "expect": {...}}
     ],
     "final": {...}}                      # checked on GET /api/calls/{id} after the steps
  ]
}
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import Conversation, make_settings

SCENARIOS = sorted((Path(__file__).parent / "scenarios").glob("*.json"))


def _low(s: Any) -> str:
    return str(s or "").lower()


def check_turn(where: str, r: dict, exp: dict) -> None:
    reply = _low(r.get("reply"))
    for s in exp.get("reply_has", []):
        assert _low(s) in reply, f"{where}: reply should contain {s!r}: {r.get('reply')!r}"
    if any_of := exp.get("reply_has_any"):
        assert any(_low(s) in reply for s in any_of), f"{where}: reply should contain one of {any_of}: {r.get('reply')!r}"
    for s in exp.get("reply_lacks", []):
        assert _low(s) not in reply, f"{where}: reply should not contain {s!r}: {r.get('reply')!r}"
    for key in ("language", "intent", "ended", "status", "failure_reason", "next_action"):
        if key in exp:
            assert r.get(key) == exp[key], f"{where}: {key} = {r.get(key)!r}, expected {exp[key]!r}"
    lead = r.get("lead") or {}
    for fld, want in exp.get("lead", {}).items():
        got = lead.get(fld)
        assert _low(got) == _low(want), f"{where}: lead.{fld} = {got!r}, expected {want!r}"
    for fld in exp.get("lead_set", []):
        assert lead.get(fld), f"{where}: lead.{fld} should be set: {lead}"
    for fld in exp.get("lead_null", []):
        assert not lead.get(fld), f"{where}: lead.{fld} should be empty, is {lead.get(fld)!r}"
    if "pending" in exp:
        got = [p["field"] for p in r.get("pending_clarifications", [])]
        assert got == exp["pending"], f"{where}: pending clarifications {got}, expected {exp['pending']}"
    if "unconfirmed" in exp:
        assert sorted(lead.get("unconfirmed_fields") or []) == sorted(exp["unconfirmed"]), f"{where}: unconfirmed {lead}"
    if "tier" in exp:
        assert (r.get("qualification") or {}).get("tier") == exp["tier"], f"{where}: tier {r.get('qualification')}"
    for ct in exp.get("changes", []):  # e.g. {"field": "budget", "change_type": "contradiction"}
        assert any(all(c.get(k) == v for k, v in ct.items()) for c in r.get("field_changes", [])), (
            f"{where}: expected change {ct} in {r.get('field_changes')}"
        )


def check_final(where: str, d: dict, exp: dict, client: TestClient) -> None:
    for key in ("status", "outcome", "failure_reason", "interruptions", "language_switches", "silence_reprompts", "retries"):
        if key in exp:
            assert d.get(key) == exp[key], f"{where}: call.{key} = {d.get(key)!r}, expected {exp[key]!r}"
    types = [e["type"] for e in d.get("events", [])]
    for t in exp.get("events", []):
        assert t in types, f"{where}: event {t!r} missing from {types}"
    if "tier" in exp or "lead" in exp:
        lead = client.get(f"/api/leads/{d['lead_id']}").json()
        if "tier" in exp:
            assert lead["tier"] == exp["tier"], f"{where}: lead tier {lead['tier']}, expected {exp['tier']}"
        for fld, want in exp.get("lead", {}).items():
            assert _low(lead.get(fld)) == _low(want), f"{where}: lead.{fld} = {lead.get(fld)!r}, expected {want!r}"
    if exp.get("interrupted_turn_ends_with_ellipsis"):
        cut = [t for t in d["turns"] if t["speaker"] == "agent" and t["interrupted"]]
        assert cut and all(t["text"].endswith("…") for t in cut), f"{where}: interrupted turns {cut}"
    if exp.get("summary"):
        assert d.get("summary"), f"{where}: no summary"


@pytest.mark.parametrize("path", SCENARIOS, ids=[p.stem for p in SCENARIOS])
def test_scenario(path: Path, tmp_path) -> None:
    sc = json.loads(path.read_text(encoding="utf-8"))
    app = create_app(make_settings(tmp_path, **sc.get("settings", {})))
    with TestClient(app) as client:
        for ci, call in enumerate(sc["calls"], 1):
            c = Conversation(client, **call.get("create", {}))
            for s in call.get("greeting_has", []):
                assert _low(s) in _low(c.greeting), f"call {ci} greeting should contain {s!r}: {c.greeting!r}"
            for si, step in enumerate(call["steps"], 1):
                where = f"call {ci} step {si}"
                if "say" in step:
                    kw = {"confidence": step["confidence"]} if "confidence" in step else {}
                    r = c.say(step["say"], **kw)
                elif "silence" in step:
                    r = c.silence()
                elif "barge_in" in step:
                    resp = client.post(f"/api/calls/{c.id}/barge-in", json={"heard_text": step["barge_in"]})
                    assert resp.status_code == 204, resp.text
                    continue
                elif "end" in step:
                    r = c.end(step["end"])
                else:
                    raise AssertionError(f"{where}: unknown step {step}")
                check_turn(where, r, step.get("expect", {}))
            if "final" in call:
                d = c.detail(wait_for_summary=bool(call["final"].get("summary")))
                check_final(f"call {ci} final", d, call["final"], client)


def test_at_least_15_scenarios() -> None:
    assert len(SCENARIOS) >= 15
