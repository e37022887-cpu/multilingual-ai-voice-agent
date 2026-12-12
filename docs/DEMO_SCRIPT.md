# Demo video script (about 6 minutes)

A screen recording of the dashboard and the Test call page, with you speaking as the caller. Use **headphones** so the agent's voice doesn't feed back into the microphone, and **Microsoft Edge or Chrome**.

## Before recording

1. Start both servers (backend, then `npm run dev` or the public link).
2. Seed example data so the dashboard isn't empty: `.venv\Scripts\python scripts\seed_demo.py` (from `backend/`).
3. On Test call: Interrupting the agent = **As soon as I speak**, Agent voice = **Server: elevenlabs** (or Browser voice), Microphone **on**.
4. Have the Overview page open in a second tab.

Each segment lists what to show, what to say as the caller, and what to point out. Times are approximate.

---

### 1. Intro (0:00–0:30)

**Show:** Overview page.
**Narrate:** "This is a multilingual AI sales agent for a real-estate company. It takes calls in English, Hindi and Hinglish, qualifies the lead live, and handles changes, contradictions and off-topic questions without losing track. Everything lands on this dashboard."
**Point out:** calls per day by result, qualification rate, languages, the live activity feed.

### 2. A normal call in English (0:30–1:45)

**Show:** Test call → New caller → Start call.

| You say | Point out |
|---|---|
| "Hi, I'm Rahul, I'm looking for a 2BHK in Pune." | The lead card fills in: name, requirement, location |
| "My budget is around 60 lakh." | Budget stored as a range (₹54–66 lakh) because of "around" |
| "Within three months. Can I come and see the flat this weekend?" | **Interest = High** without being asked: judged from the timeline and the visit request. The agent acknowledges the visit |
| "Call me tomorrow at 10 pm." | Agent declines politely: calls are between 9 AM and 8 PM |
| "OK, tomorrow at 5 pm." | Agent confirms in natural speech ("tomorrow, Monday the 14th, at 5 PM"), the lead turns **HOT 90/90**, call ends itself |

### 3. Interrupting the agent (1:45–2:30)

**Show:** New caller, start call.
While the agent is in the middle of its greeting or a question, cut in: "Sorry, sorry, I want a 3BHK actually."
**Point out:** the agent stops speaking at once; the unheard part of its sentence is struck through; the transcript stores only what you heard; the requirement updates and the agent carries on from there.

### 4. Hinglish and switching language (2:30–3:30)

Switch "I'll speak in" to **Hindi (hi-IN)** in the live call.

| You say | Point out |
|---|---|
| "Mera naam Amit hai, mujhe Mumbai mein 3BHK chahiye." | Language badge: Hinglish; the agent answers in Hinglish |
| "मेरा बजट डेढ़ करोड़ है।" | Switches to Hindi; ₹1.5 crore understood from "डेढ़ करोड़"; the event log shows a language switch |

### 5. Contradiction and off-topic (3:30–4:30)

| You say | Point out |
|---|---|
| "My budget is 50 lakh." | Stored |
| "Budget 80 lakh." | **Not overwritten**: the agent asks "Earlier you mentioned ₹50 lakh, and now ₹80 lakh. Which should I note?"; "Waiting to clarify" panel |
| "By the way, who won the cricket match?" | Answered briefly, then straight back to the open question |
| "The new one, 80 lakh." | Clarification resolved; the change log shows contradiction → resolved |

### 6. Memory across calls (4:30–5:00)

Hang up, keep the **same phone number**, start again.
**Point out:** the agent greets you by name and recalls the requirement, location and budget from last time.

### 7. Silence and a failed call (5:00–5:20)

Start a call and stay silent. **Point out:** "Hello, are you still there?" twice, then a polite goodbye; the call shows **Silence timeout** as the reason.

### 8. The dashboard (5:20–6:00)

- **Calls → the call from segment 5:** summary, stereo recording (caller left, agent right), transcript with language, intent and latency per turn, event log, field-change timeline.
- **Leads:** sort by tier; open one; the score breakdown shows which rules matched and what's still worth asking.
- **Qualification rules:** change "Budget >= 50 lakh" to 70 lakh, run the test, activate, and **Re-score** a lead to show the tier change.

**Close:** "Every call is saved: transcript, recording, outcome and summary. The qualification rules are configurable without code, and the agent remembers each customer across calls."

---

## Backup plan if the microphone misbehaves

Untick **Use my microphone** and type the same lines: they go through the same pipeline, and the agent still speaks its replies.
