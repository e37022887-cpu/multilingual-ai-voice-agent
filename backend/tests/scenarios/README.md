# Conversation scenarios

Each JSON file is a scripted call (or several calls from the same number) played against the real API with the offline brain, and checked turn by turn: what the agent extracted, what it said and didn't say, clarifications, the call's result and the events logged.

Run them (from `backend/`):

```powershell
.venv\Scripts\python -m pytest tests\test_scenarios.py -v
```

| # | Scenario | Covers | First caller line |
|---|---|---|---|
| 01 | [English caller qualifies and books a callback](01_happy_path_english.json) | requirement extraction, budget parsing, qualification, callback scheduling, summary | “Hi, I'm Rahul Sharma, looking for a 2BHK in Pune” |
| 02 | [Hinglish caller, replies stay in Hinglish](02_hinglish_full_flow.json) | Hinglish detection, Hinglish replies, Indian number words | “Mera naam Amit hai, mujhe Mumbai mein 3BHK chahiye” |
| 03 | [Caller speaks only Hindi (Devanagari)](03_hindi_devanagari.json) | Hindi detection, Devanagari replies, Hindi city names | “मेरा नाम सुरेश है, मुझे दिल्ली में 2BHK चाहिए” |
| 04 | [Caller switches from English to Hindi mid-call](04_language_switch_mid_call.json) | mid-call language switching, context kept across languages | “Hello, I am Neha, I need a 2BHK in Bengaluru” |
| 05 | [Caller changes the requirement and the agent carries on](05_requirement_change.json) | requirement change, no context loss | “I'm Kiran, 2BHK in Pune” |
| 06 | [Two different budgets: the agent asks which is right](06_budget_contradiction_resolved.json) | contradiction detection, clarification, resolution | “I'm Vikas, 2BHK in Pune, budget 50 lakh” |
| 07 | [Caller never settles a contradiction: newest value kept, flagged unconfirmed](07_contradiction_dodged.json) | unresolved contradiction, unconfirmed fields | “I'm Ravi, 2BHK in Pune, budget 50 lakh” |
| 08 | [Off-topic question answered briefly, then back to business](08_off_topic_redirected.json) | off-topic handling, context kept | “I'm Priyanka, I want a villa in Bengaluru” |
| 09 | [Caller stays off-topic: the agent closes politely](09_repeated_off_topic_ends.json) | off-topic limit, graceful close | “What's the weather like?” |
| 10 | [Caller is not interested: polite close, lead disqualified](10_not_interested.json) | not-interested intent, disqualification | “Not interested, please don't call again” |
| 11 | [Caller asks for a real person](11_escalation_to_human.json) | escalation | “I'm Meera. Can I talk to a real person please?” |
| 12 | [Caller goes silent: two reprompts, then the call ends](12_silence_timeout.json) | silence detection, reprompts, failure reason | “(silence)” |
| 13 | [Bad line: the agent asks to repeat, then gives up gracefully](13_unclear_audio_retries.json) | low STT confidence, retries, failure reason | “mumble” |
| 14 | [Caller interrupts: only what they heard is kept](14_barge_in.json) | barge-in, transcript trimming | “I am Tara” |
| 15 | [Second call: the agent remembers the caller](15_returning_customer_memory.json) | memory across calls, personalised greeting | “My name is Vikram, I want a 3BHK in Bengaluru” |
| 16 | [Interest judged from behaviour, never asked](16_interest_inferred.json) | interest inference, site-visit request | “I'm Sameer, looking for a 2BHK in Pune” |
| 17 | [Callback outside calling hours is asked again](17_callback_time_rules.json) | callback validation, natural date phrasing | “I'm Dev, 3BHK in Mumbai, budget 2 crore, within 3 months” |
| 18 | [Budget below the minimum: disqualified by the rules](18_low_budget_disqualified.json) | configurable qualification rules, disqualification | “I'm Priya, 1BHK in Hyderabad, budget 10 lakh” |
| 19 | [Returning number gives a new name and city](19_returning_caller_new_details.json) | name correction, contradiction on a remembered field | “Hi, I am Kavya, I want a 2BHK in Pune” |
| 20 | [Male salesperson uses masculine Hindi](20_male_agent_hindi_grammar.json) | salesperson persona, gendered Hindi grammar | “mujhe ghar chahiye, mera naam Kiran hai” |

## Format

```json
{
  "title": "...", "covers": ["..."],
  "settings": {"agent_gender": "male"},
  "calls": [{
    "create": {"customer_phone": "+91...", "direction": "inbound"},
    "greeting_has": ["Horizon Realty"],
    "steps": [
      {"say": "I'm Kiran, 2BHK in Pune", "expect": {"lead": {"requirement": "2BHK"}}},
      {"say": "mumble", "confidence": 0.2, "expect": {"intent": "unclear"}},
      {"silence": true, "expect": {"ended": false}},
      {"barge_in": "words the caller heard before interrupting"},
      {"end": "hangup"}
    ],
    "final": {"status": "completed", "outcome": "qualified", "tier": "HOT", "events": ["barge_in"]}
  }]
}
```

Turn checks (`expect`): `reply_has`, `reply_has_any`, `reply_lacks`, `language`, `intent`, `next_action`, `ended`, `status`, `failure_reason`, `lead` (exact values), `lead_set`, `lead_null`, `pending`, `unconfirmed`, `tier`, `changes`.
Call checks (`final`): `status`, `outcome`, `failure_reason`, `tier`, `lead`, `events`, `interruptions`, `language_switches`, `silence_reprompts`, `retries`, `summary`, `interrupted_turn_ends_with_ellipsis`.

These run on the offline brain so they're free and deterministic. With an Anthropic key the same calls exercise Claude; its wording differs, so check behaviour (fields, clarifications, results) rather than exact phrases.
