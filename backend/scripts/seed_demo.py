"""Fill a running backend with a few demo calls so the dashboard has data.

    .venv\\Scripts\\python scripts/seed_demo.py [--url http://localhost:8000]

Each conversation goes through the normal REST API (text mode), so leads, scores,
field changes, summaries and memories are produced exactly as in a real call.
"""

from __future__ import annotations

import argparse

import httpx

CONVERSATIONS: list[dict] = [
    {
        "phone": "+919800000001",
        "turns": ["Hi, my name is Rahul Sharma", "I want a 2BHK in Pune", "My budget is 60 lakh",
                  "within 3 months", "very interested, I want to visit soon", "tomorrow 5pm works"],
    },
    {
        "phone": "+919800000002",
        "turns": ["mera naam Amit hai", "mujhe Mumbai mein 3 bhk chahiye", "budget dedh crore hai",
                  "actually budget 1 crore hi hai", "haan 1 crore final", "agle mahine tak", "kal shaam 6 baje call karna"],
    },
    {
        "phone": "+919800000003",
        "turns": ["Hello, I'm Neha", "Looking for a villa in Bangalore", "Who won the cricket match yesterday?",
                  "Okay, budget is around 2 crore", "maybe in a year", "not very sure yet"],
    },
    {
        "phone": "+919800000004",
        "turns": ["I'm not interested, please don't call again"],
    },
    {
        "phone": "+919800000005",
        "turns": ["मेरा नाम सुरेश है", "मुझे दिल्ली में 2BHK फ्लैट चाहिए", "बजट 40 लाख है", "छह महीने में"],
        "silence": 3,
    },
    {
        "phone": "+919800000006",
        "turns": ["Hi this is Priyanka, I need a 1BHK in Hyderabad", "budget 10 lakh only"],
    },
]


def run(url: str) -> None:
    with httpx.Client(base_url=url, timeout=20) as c:
        for conv in CONVERSATIONS:
            call = c.post("/api/calls", json={"channel": "text", "customer_phone": conv["phone"]}).json()
            cid = call["call_id"]
            ended = False
            for text in conv["turns"]:
                r = c.post(f"/api/calls/{cid}/turns", json={"text": text, "confidence": 0.93}).json()
                if r.get("ended"):
                    ended = True
                    break
            for _ in range(conv.get("silence", 0)):
                if ended:
                    break
                ended = c.post(f"/api/calls/{cid}/silence").json().get("ended", False)
            if not ended:
                c.post(f"/api/calls/{cid}/end", json={"reason": "hangup"})
            detail = c.get(f"/api/calls/{cid}").json()
            print(f"{conv['phone']}: {detail['status']:<10} {detail['outcome'] or detail['failure_reason']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    run(ap.parse_args().url)
