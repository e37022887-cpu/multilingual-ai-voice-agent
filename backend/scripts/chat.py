"""Talk to the agent in your terminal (text mode), against a running backend.

    python scripts/chat.py                      # new inbound call
    python scripts/chat.py --phone +919800000001 --outbound
    python scripts/chat.py --url http://localhost:8000

Commands during the call:  /silence  /barge <heard text>  /end  /quit
"""

from __future__ import annotations

import argparse
import json
import sys

import httpx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--phone")
    ap.add_argument("--name")
    ap.add_argument("--outbound", action="store_true")
    ap.add_argument("--lang", choices=["en", "hi", "hinglish"])
    ap.add_argument("--debug", action="store_true", help="print extracted fields and score each turn")
    args = ap.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    http = httpx.Client(base_url=args.url, timeout=60)
    r = http.post("/api/calls", json={
        "direction": "outbound" if args.outbound else "inbound", "channel": "text",
        "customer_phone": args.phone, "customer_name": args.name, "language": args.lang,
    })
    r.raise_for_status()
    call = r.json()
    cid = call["call_id"]
    print(f"[call {cid}]  brain={http.get('/health').json()['brain']}")
    print(f"AGENT: {call['greeting']}")

    while True:
        try:
            text = input("YOU:   ").strip()
        except (EOFError, KeyboardInterrupt):
            text = "/end"
        if text in ("/quit", "/end"):
            res = http.post(f"/api/calls/{cid}/end", json={"reason": "hangup"})
            if res.status_code == 200:
                print(f"[ended] {json.dumps(res.json(), ensure_ascii=False)}")
            break
        if text == "/silence":
            res = http.post(f"/api/calls/{cid}/silence")
        elif text.startswith("/barge"):
            http.post(f"/api/calls/{cid}/barge-in", json={"heard_text": text[len("/barge"):].strip()})
            print("[barge-in recorded]")
            continue
        else:
            res = http.post(f"/api/calls/{cid}/turns", json={"text": text})
        if res.status_code != 200:
            print(f"[error {res.status_code}] {res.text}")
            break
        turn = res.json()
        if turn.get("filler"):
            print(f"AGENT: {turn['filler']}")
        print(f"AGENT: {turn['reply']}")
        if args.debug:
            q = turn.get("qualification") or {}
            print(f"  [{turn.get('language')} | intent={turn.get('intent')} | next={turn.get('next_action')} | "
                  f"{q.get('tier')} {q.get('score')}/{q.get('max_score')}]")
            for ch in turn.get("field_changes", []):
                print(f"  [{ch['change_type']}] {ch['field']}: {ch['old']} -> {ch['new']}")
            for p in turn.get("pending_clarifications", []):
                print(f"  [pending] {p['field']}: {p['previous']} vs {p['new']}")
        if turn.get("ended"):
            print(f"[call ended] status={turn['status']} outcome={turn['outcome']} failure={turn['failure_reason']}")
            break


if __name__ == "__main__":
    main()
