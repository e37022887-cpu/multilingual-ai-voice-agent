# Multilingual AI Voice Agent — Step 1: Architecture

> Status: **Draft for approval**. Nothing is built yet. Decisions marked **[Decision]** are defaults you can change before Step 2.

---

## 1. Key decisions

| Area | Choice | Why |
|---|---|---|
| Languages | **English + Hindi**, with **Hinglish** (mixed) handled as its own mode | Hindi has the best STT/TTS support among Indian languages; Hinglish is how most real Indian sales calls sound |
| Call channel | **Browser mic simulator first** (WebSocket audio from the dashboard), **Twilio Media Streams optional** | You can demo for free; real phone calls use the same pipeline through an adapter |
| STT | **Deepgram Nova-3 streaming** (`language=multi`, handles en/hi code-switching). Fallback: the browser's Web Speech API (Chrome/Edge, `hi-IN`/`en-IN`) | Fast streaming, per-word language tags, endpointing built in. *Changed in Step 3: local Whisper was dropped (no Python 3.15 wheels); the browser fallback costs nothing and needs no GPU* |
| TTS | **Sarvam AI Bulbul** (natural Hindi + Indian English). Swappable: ElevenLabs / Cartesia. Fallback: browser `speechSynthesis` | Best Indian-accent voices; one interface for all providers |
| LLM | **Claude** (`claude-sonnet-5-5` for live turns, `claude-haiku-5-5` for summaries and fallback extraction) | Streaming plus tool calling gives a spoken reply and structured data in one request |
| Backend | Python 3.11+, **FastAPI**, asyncio, **SQLAlchemy 2 + Alembic** | Native WebSockets, async provider SDKs |
| Database | **SQLite by default**, PostgreSQL through `DATABASE_URL` | No setup to run locally; Postgres for production |
| Frontend | **Next.js 16 (App Router, Cache Components) + Tailwind 4 + Recharts** | Dashboard and Test Call page in one app |
| Provider modes | `STT_PROVIDER` = auto / deepgram / browser / mock, `TTS_PROVIDER` = auto / sarvam / elevenlabs / browser / mock. `auto` uses a cloud provider when its key is set, otherwise the browser | Tests run with no API keys; the demo works even if a provider is down |

---

## 2. System architecture

```mermaid
flowchart LR
    subgraph Client["Clients"]
        B["Browser Test Call<br/>(mic → AudioWorklet 16kHz PCM,<br/>client VAD, audio player)"]
        T["Twilio phone call<br/>(Media Streams, μ-law 8kHz)"]
        D["Analytics Dashboard<br/>(Next.js)"]
    end

    subgraph API["FastAPI backend"]
        WS["/ws/call/{id}<br/>/ws/twilio"]
        REST["REST API<br/>/api/*"]
        subgraph Core["Call Orchestrator (one per live call)"]
            SM["State machine<br/>+ timers (silence, retry)"]
            STT["STT adapter<br/>Deepgram / Browser / Mock"]
            LLM["Agent brain<br/>Claude streaming + structured output"]
            TTS["TTS adapter<br/>Sarvam / ElevenLabs / Browser"]
            MEM["Memory manager<br/>short-term + long-term"]
            QE["Qualification engine<br/>(JSON rules)"]
            REC["Recorder<br/>(mix caller + agent → WAV)"]
        end
        POST["Post-call worker<br/>summary, outcome, final score"]
    end

    DB[("SQLite / Postgres")]
    FS[("storage/recordings")]

    B <-->|"PCM frames + JSON control"| WS
    T <-->|"media events"| WS
    D <-->|"HTTP + live events WS"| REST
    WS --> SM
    SM --> STT --> SM
    SM --> LLM --> TTS --> WS
    LLM <--> MEM
    LLM --> QE
    MEM <--> DB
    QE --> DB
    SM --> REC --> FS
    SM -->|"call ended"| POST --> DB
    REST <--> DB
```

**How one turn works**

1. Caller audio streams to STT. Interim transcripts arrive continuously; a *final* transcript arrives when Deepgram detects end of speech (around 300 ms of silence).
2. The orchestrator builds a prompt from: system persona, active qualification rules, the current lead record, long-term memory (earlier calls), and the call history so far.
3. **One streaming Claude request** returns a single JSON object, guaranteed valid by **structured outputs** (`output_config.format`):
   - `reply` is the **first field**. An incremental parser pulls its text out of the stream as it arrives and sends it to TTS sentence by sentence, keeping time-to-first-audio low.
   - The rest of the object is the turn record: language, intent, extracted fields with change type, off-topic flag, stage and next action.
4. The orchestrator applies the field updates through the clarification manager, logs field changes and contradictions, re-scores the lead, and pushes live events to the dashboard.
5. Retries: no first token within 6 s, or an API error, means a filler line ("One moment...") and a retry; the last retry uses the faster summary model. Refusals return a safe redirect line, and server-side refusal fallback is on by default.

> *Changed from the first draft:* the draft had "text first, then a `record_turn` tool call". On Claude Sonnet 5.5, text written before a tool call can come back as a thinking block instead of text, which would break the spoken reply. Structured outputs avoid that, and they also guarantee the JSON is always valid.

---

## 3. Conversation state machine

```mermaid
stateDiagram-v2
    [*] --> Connecting
    Connecting --> Greeting: media connected
    Connecting --> Failed: connect timeout / no answer

    Greeting --> Listening: greeting + recording consent played

    Listening --> Thinking: final transcript (confidence ≥ threshold)
    Listening --> Clarifying: low confidence / empty transcript
    Listening --> SilencePrompt: no speech for 7s

    SilencePrompt --> Listening: reprompt played ("Are you still there?")
    SilencePrompt --> Ending: 2 reprompts unanswered → SILENCE_TIMEOUT

    Clarifying --> Listening: "Sorry, could you repeat that?" (max 2)
    Clarifying --> Ending: retries exhausted → UNCLEAR_AUDIO

    Thinking --> Speaking: first sentence ready
    Thinking --> Recovering: LLM timeout or error
    Recovering --> Thinking: retry with backoff (max 2)
    Recovering --> Speaking: canned filler in caller's language
    Recovering --> Ending: retries exhausted → LLM_ERROR

    Speaking --> Listening: playback finished
    Speaking --> Interrupted: caller speaks (barge-in)
    Interrupted --> Listening: TTS + LLM cancelled, history trimmed

    Speaking --> Ending: next_action ∈ {end_call, schedule_callback, escalate}
    Ending --> Completed: goodbye played
    Listening --> Dropped: socket closed unexpectedly

    Completed --> PostCall
    Dropped --> PostCall
    Failed --> PostCall
    PostCall --> [*]: summary, outcome, final score saved
```

The **dialogue stages** (`intro → discovery → qualification → objection_handling → closing`) are tracked separately from these transport states. They are guidance in the prompt, not a fixed script: Claude can jump stages when the caller does (for example, the caller gives a budget before being asked).

---

## 4. Barge-in (interruption) flow

```mermaid
sequenceDiagram
    participant C as Caller (browser)
    participant O as Orchestrator
    participant L as Claude (streaming)
    participant T as TTS

    O->>L: generate reply
    L-->>O: "Great, for a 2BHK in Pune..." (sentence 1)
    O->>T: synthesize sentence 1
    T-->>C: audio chunks (each tagged with a mark id)
    C-->>O: playback_mark (chars played so far)
    Note over C: Caller starts talking mid-sentence
    C->>C: client VAD fires → stop playback within ~50 ms
    C->>O: {type: "barge_in", played_chars: 42}
    O->>L: cancel stream (asyncio task cancel)
    O->>T: cancel pending synthesis
    O->>O: trim agent message to the 42 played chars, mark interrupted=true
    O->>O: log call_event(barge_in)
    C->>O: caller audio continues → STT
    O->>L: next turn (prompt notes: "you were interrupted after '...'")
```

- **Two layers of detection.** The client VAD (energy threshold plus a 150 ms minimum, so short noises don't trigger it) stops playback instantly. The server confirms with STT `SpeechStarted` events. For Twilio, where there is no client VAD, the server sends a `clear` message to flush Twilio's audio buffer.
- **Accurate history.** Claude only "remembers" saying the words the caller actually heard. This avoids the agent assuming the caller heard information they talked over.
- **Echo guard.** The browser's echo cancellation is on, and the VAD threshold goes up while the agent is speaking, so the agent's own voice doesn't trigger a barge-in.

---

## 5. Language detection and switching

```mermaid
flowchart LR
    A["Caller utterance"] --> B["Deepgram multi<br/>per-word language tags"]
    B --> C{"Share of Hindi words"}
    C -->|"> 70%"| H["hi"]
    C -->|"< 30%"| E["en"]
    C -->|"otherwise"| X["hinglish"]
    H & E & X --> D["Claude confirms the language<br/>in the turn record"]
    D --> F["Reply language = caller's latest language<br/>(sticky: switches only after 1 clear utterance)"]
    F --> G["TTS voice chosen per sentence<br/>hi-IN / en-IN"]
```

- Hindi replies are written in **Devanagari** for TTS. Transcripts also store a romanized copy so the dashboard is readable to non-Hindi readers.
- Every transcript turn stores its `language`. Each switch is logged as a `language_switch` event and counted on the call.

---

## 6. Memory and context flow

```mermaid
flowchart TB
    subgraph LT["Long-term (across calls)"]
        CU["customers<br/>name, phone, preferred language"]
        LE["leads<br/>current structured record"]
        CM["customer_memories<br/>facts, preferences, past call summaries"]
    end
    subgraph ST["Short-term (this call)"]
        H["Turn history<br/>(last 20 turns kept verbatim)"]
        RS["Rolling summary<br/>(older turns compressed by Haiku)"]
        FC["Pending clarifications<br/>(unresolved contradictions)"]
    end
    P["Prompt builder"] --> L["Claude turn"]
    CU & LE & CM --> P
    H & RS & FC --> P
    L -->|"turn record"| U["Apply updates"]
    U --> LE
    U --> FCH["field_changes<br/>(audit trail: old → new)"]
    U --> FC
    E["Call ended"] --> S["Haiku summarizer"] --> CM
```

When a known caller rings back (matched by phone number or customer ID), the agent greets them by name and continues from the last call, e.g. *"Last time you mentioned a 2BHK under ₹60 lakh. Is that still right?"*

---

## 7. Advanced challenge: changes, contradictions and off-topic questions

Each turn record lets Claude report each case explicitly, and the orchestrator handles it deterministically:

| Situation | Example | What the turn record reports | What the system does |
|---|---|---|---|
| **Requirement change** | "Actually, I want a 3BHK instead" | `field_updates: [{field: requirement, value: "3BHK", change_type: "update"}]` | Updates the lead, logs `field_changes(old=2BHK, new=3BHK)`, re-scores. The spoken reply acknowledges the change: *"Got it, switching to 3BHK."* |
| **Contradiction** | Said "₹50 lakh" earlier, now "around 80" | `contradictions: [{field: budget, previous: 50L, new: 80L, resolved: false}]` | Keeps the **old value** and adds a *pending clarification*. The reply asks: *"Earlier you said ₹50 lakh, now ₹80 lakh. Which should I note?"* The next answer resolves it and the confirmed value is saved with `change_type=correction`. |
| **Off-topic** | "Do you know who won the match yesterday?" | `off_topic: true` | Answers briefly or declines politely, then returns to the conversation: *"...anyway, you were telling me about your timeline."* The current stage and pending questions are unchanged. |
| **Contradiction ignored twice** | Caller dodges the clarification | — | Keeps the most recent value, marks it `unconfirmed`, and lists it in the call summary for a human to check. |

Nothing is lost: the full audit trail is in `field_changes`, and the dashboard shows a timeline of changes for each lead.

**Turn record schema (summary; full schema in `backend/app/agent/prompts.py`)**

```json
{
  "language": "en | hi | hinglish",
  "intent": "provide_info | ask_question | change_requirement | object | off_topic | request_callback | not_interested | request_human | greeting | goodbye | unclear",
  "field_updates": [{ "field": "name|requirement|budget|interest_level|preferred_callback_time|timeline|location", "value": "...", "normalized": {}, "change_type": "initial|update|correction", "confidence": 0.0 }],
  "contradictions": [{ "field": "...", "previous": "...", "new": "...", "resolved": false }],
  "off_topic": false,
  "sentiment": "positive|neutral|negative",
  "stage": "intro|discovery|qualification|objection_handling|closing",
  "next_action": "continue|clarify|schedule_callback|escalate_to_human|end_call"
}
```

Budget is normalized from free speech ("pachaas lakh", "50L", "half a crore") to `{min, max, currency: "INR"}`. Callback time is normalized from phrases like "kal shaam 5 baje" ("tomorrow 5pm") to an ISO datetime in the caller's timezone (default `Asia/Kolkata`).

---

## 8. Configurable lead qualification

Rule sets are stored in the database (`qualification_rule_sets`) as versioned JSON, editable from the dashboard. A default rule set is loaded on first run.

```json
{
  "name": "Real Estate — Default",
  "version": 1,
  "required_fields": ["name", "requirement", "budget"],
  "disqualifiers": [
    { "field": "intent", "op": "eq", "value": "not_interested", "reason": "NOT_INTERESTED" },
    { "field": "budget.max", "op": "lt", "value": 1500000, "reason": "BUDGET_TOO_LOW" }
  ],
  "scoring": [
    { "field": "interest_level", "op": "eq", "value": "high", "points": 30 },
    { "field": "interest_level", "op": "eq", "value": "medium", "points": 15 },
    { "field": "budget.max", "op": "gte", "value": 5000000, "points": 25 },
    { "field": "timeline_months", "op": "lte", "value": 3, "points": 20 },
    { "field": "preferred_callback_time", "op": "exists", "points": 10 },
    { "field": "name", "op": "exists", "points": 5 }
  ],
  "tiers": [
    { "min_score": 60, "label": "HOT", "status": "qualified" },
    { "min_score": 35, "label": "WARM", "status": "nurture" },
    { "min_score": 0, "label": "COLD", "status": "unqualified" }
  ]
}
```

Supported operators: `eq, neq, gt, gte, lt, lte, in, contains, exists, missing`. The engine is a pure function, `score(lead, rules) → {score, tier, status, matched_rules[], missing_fields[], disqualified_reason}`, so it is easy to unit test. Its result is also passed to Claude, which then asks about the missing fields that are worth the most points.

---

## 9. Database schema

```mermaid
erDiagram
    customers ||--o{ leads : has
    customers ||--o{ calls : makes
    customers ||--o{ customer_memories : remembers
    leads ||--o{ calls : "discussed in"
    leads ||--o{ field_changes : audit
    calls ||--o{ transcript_turns : contains
    calls ||--o{ call_events : logs
    calls ||--o{ field_changes : "caused"
    qualification_rule_sets ||--o{ leads : "scored by"

    customers {
        uuid id PK
        string phone UK
        string name
        string email
        string preferred_language
        datetime created_at
        datetime updated_at
    }
    leads {
        uuid id PK
        uuid customer_id FK
        text requirement
        string location
        bigint budget_min
        bigint budget_max
        string budget_currency
        string budget_raw
        string interest_level "high|medium|low"
        datetime preferred_callback_time
        string callback_raw
        int timeline_months
        int score
        string tier "HOT|WARM|COLD"
        string qualification_status
        json qualification_details
        json unconfirmed_fields
        uuid rule_set_id FK
        datetime updated_at
    }
    calls {
        uuid id PK
        uuid customer_id FK
        uuid lead_id FK
        string direction "inbound|outbound"
        string channel "browser|twilio"
        string status "queued|ringing|in_progress|completed|failed|dropped"
        string outcome "qualified|callback_scheduled|nurture|not_interested|escalated|unqualified"
        string failure_reason "SILENCE_TIMEOUT|DROPPED|UNCLEAR_AUDIO|LLM_ERROR|STT_ERROR|NO_ANSWER|UNQUALIFIED|null"
        datetime started_at
        datetime answered_at
        datetime ended_at
        float duration_s
        json languages_used
        int language_switches
        int interruptions
        int silence_reprompts
        int retries
        float avg_response_latency_ms
        string recording_path
        text summary
        string next_action
        string sentiment
        json metadata
    }
    transcript_turns {
        uuid id PK
        uuid call_id FK
        int seq
        string speaker "agent|customer|system"
        text text
        text text_romanized
        string language
        float stt_confidence
        int start_ms
        int end_ms
        bool interrupted
        string intent
        int latency_ms
    }
    field_changes {
        uuid id PK
        uuid lead_id FK
        uuid call_id FK
        int turn_seq
        string field
        string old_value
        string new_value
        string change_type "initial|update|contradiction|correction"
        bool resolved
        datetime created_at
    }
    call_events {
        uuid id PK
        uuid call_id FK
        int ts_ms
        string type "state_change|barge_in|silence_reprompt|retry|language_switch|llm_timeout|stt_reconnect|error"
        json payload
    }
    customer_memories {
        uuid id PK
        uuid customer_id FK
        uuid source_call_id FK
        string kind "fact|preference|call_summary"
        text content
        datetime created_at
    }
    qualification_rule_sets {
        uuid id PK
        string name
        int version
        bool is_active
        json rules
        datetime created_at
    }
```

---

## 10. API surface

**REST** (prefix `/api`)

| Method | Path | Purpose |
|---|---|---|
| POST | `/calls` | Create a call (`direction`, `channel`, `customer_phone?`), returns `call_id` and WebSocket URL |
| POST | `/calls/outbound` | Start an outbound call (Twilio dials the number, or a browser simulated "ring") |
| GET | `/calls` | List calls with filters: status, outcome, failure_reason, language, date range |
| GET | `/calls/{id}` | Call detail: metadata, turns, events, field changes, summary |
| GET | `/calls/{id}/recording` | Stream the WAV recording |
| POST | `/calls/{id}/end` | Force-end a call |
| GET/POST/PATCH | `/customers`, `/customers/{id}` | Customer CRUD, including memories |
| GET/PATCH | `/leads`, `/leads/{id}` | Leads (manual edits are recorded as `field_changes`) |
| POST | `/leads/{id}/rescore` | Re-run qualification |
| GET/POST/PUT | `/rules`, `/rules/{id}/activate` | Manage qualification rule sets |
| POST | `/rules/validate` | Dry-run a rule set against a sample lead |
| GET | `/analytics/overview` | KPIs: totals, qualification rate, avg duration, failure breakdown, language mix |
| GET | `/analytics/timeseries` | Calls per day by outcome |
| POST | `/twilio/voice` | TwiML webhook that connects the call to `/ws/twilio` |
| GET | `/health` | Health check, including provider reachability |

**WebSockets**

- `/ws/call/{call_id}` (browser): binary frames carry 16 kHz mono PCM16. JSON control messages:
  - client → server: `start`, `barge_in {played_chars}`, `playback_mark {id}`, `playback_done`, `text_input` (typed fallback), `hangup`
  - server → client: `state`, `transcript_interim`, `transcript_final`, `agent_text`, `audio` (binary, with a mark header), `clear_audio`, `lead_update`, `event`, `call_ended {outcome, failure_reason}`
- `/ws/twilio`: Twilio Media Streams protocol, converted to and from the same internal events
- `/ws/live`: dashboard feed of live call state and lead updates

---

## 11. Failure handling and retry rules

| Failure | Detection | Recovery | Final `failure_reason` |
|---|---|---|---|
| Silence | No VAD speech for 7 s while Listening | Reprompt in caller's language, up to 2 times | `SILENCE_TIMEOUT` |
| Unclear audio | STT confidence < 0.55 or empty final | "Sorry, could you repeat that?", up to 2 times | `UNCLEAR_AUDIO` |
| LLM timeout | No first token within 6 s | Say a filler line ("One moment..."), retry with backoff (1 s, 2 s), then switch to Haiku | `LLM_ERROR` |
| STT disconnect | Provider socket closed | Reconnect up to 3 times, replaying the last 2 s of audio; then end the call | `STT_ERROR` |
| TTS failure | Error or timeout | Try the next TTS provider; last resort sends text for browser TTS | — |
| Caller hangs up | Socket closed with no goodbye | Save partial data, run summary anyway | `DROPPED` |
| Off-track replies | 3 off-topic turns in a row | Polite firm redirect; after 5, offer a callback and end | — |
| Unqualified | Disqualifier matched | Close politely; outcome `unqualified` | `UNQUALIFIED` |

Every recovery is logged in `call_events`, so the dashboard can show *why* a call failed, not only *that* it failed.

---

## 12. Folder structure

```
Project/
├── README.md                     # setup + run instructions
├── .env.example
├── docs/
│   ├── ARCHITECTURE.md           # this file
│   └── DEMO_SCRIPT.md            # Step 5
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/versions/
│   ├── app/
│   │   ├── main.py               # FastAPI app factory, routers, startup seeding
│   │   ├── config.py             # pydantic-settings, brain mode, persona, limits
│   │   ├── schemas.py            # Pydantic request/response models
│   │   ├── db/
│   │   │   ├── session.py        # async engine + session factory
│   │   │   └── models.py         # SQLAlchemy models (schema above)
│   │   ├── api/
│   │   │   ├── calls.py          # calls + text-mode turns/silence/barge-in/end
│   │   │   ├── crm.py            # customers, leads, rule sets
│   │   │   ├── analytics.py      # KPIs, timeseries, /ws/live feed
│   │   │   ├── deps.py
│   │   │   └── voice.py          # /ws/call/{id}, /ws/twilio, Twilio webhooks
│   │   ├── agent/
│   │   │   ├── orchestrator.py   # CallSession: per-call loop, retries, outcomes
│   │   │   ├── brain.py          # Claude streaming + structured turn output
│   │   │   ├── mock_brain.py     # offline rule-based brain (tests, no-key demo)
│   │   │   ├── prompts.py        # persona prompt + turn/summary JSON schemas
│   │   │   ├── clarification.py  # lead state, updates, contradictions
│   │   │   ├── memory.py         # short-term window + rolling summary
│   │   │   ├── extraction.py     # normalizers: budget, dates, timeline, name
│   │   │   └── language.py       # en/hi/hinglish detection + sticky switching
│   │   ├── voice/
│   │   │   ├── call_loop.py      # VoiceCall: listen/think/speak, barge-in, silence
│   │   │   ├── stt.py            # Deepgram streaming, browser/mock STT
│   │   │   ├── tts.py            # Sarvam, ElevenLabs, mock; fallback chain
│   │   │   ├── transports.py     # browser + Twilio audio framing
│   │   │   ├── twilio_client.py  # REST dial, signature check, TwiML
│   │   │   ├── chunker.py        # streamed reply -> sentences for TTS
│   │   │   ├── vad.py            # energy VAD with echo guard
│   │   │   ├── recorder.py       # stereo WAV (caller left, agent right)
│   │   │   └── audio.py          # PCM, mu-law, resampling, WAV
│   │   ├── qualification/
│   │   │   ├── engine.py
│   │   │   └── default_rules.json
│   │   └── services/             # store helpers, event bus
│   └── tests/
│       ├── unit/                 # engine, normalizers, state machine
│       ├── scenarios/*.json      # 15+ scripted conversations
│       └── test_scenarios.py     # runs scenarios via mock STT/TTS
├── frontend/
│   ├── public/mic-worklet.js     # mic -> 16 kHz PCM16 frames + level, in an AudioWorklet
│   └── src/
│       ├── app/
│       │   ├── page.tsx              # overview: KPIs, calls/day, outcomes, languages, live feed
│       │   ├── test-call/page.tsx    # browser call simulator
│       │   ├── calls/                # list with filters; [id]: transcript, audio, summary, changes, events
│       │   ├── leads/                # list by tier; [id]: details, score breakdown, edit, history
│       │   ├── customers/            # search; [id]: memories, leads, calls
│       │   └── rules/page.tsx        # versioned rule editor + dry run
│       ├── components/               # charts, lead panels, transcript, tables, live feed
│       └── lib/
│           ├── api.ts                # typed REST client
│           ├── useApi.ts             # fetch + polling hook
│           └── voiceClient.ts        # call socket, playback, Web Speech, VAD, barge-in
└── storage/recordings/           # gitignored
```

---

## 13. Latency budget (target: under 1.2 s from end of speech to first audio)

| Stage | Target |
|---|---|
| STT endpointing + final transcript | ~300 ms |
| Prompt build (cached system prompt) | < 20 ms |
| Claude time to first sentence | ~500 ms |
| TTS first audio chunk | ~250 ms |
| Network/playback | ~100 ms |

Prompt caching is used for the static system prompt and rules. While the agent is thinking, the dashboard shows each stage's latency per turn, which is useful in the demo.

---

## 14. Plan for the next steps

- **Step 2:** models + migrations, REST APIs, qualification engine, Claude brain with structured turn output, memory, normalizers, contradiction handling. Tested in text-only mode.
- **Step 3 (done, section 15):** voice pipeline: STT/TTS adapters, `/ws/call`, barge-in, silence timers, retries, language switching, recorder, Twilio adapter.
- **Step 4:** Next.js dashboard + Test Call page. Done: see section 16.
- **Step 5:** 15+ scenario JSONs + pytest runner, demo video script.

---

## 15. Voice pipeline as built (Step 3)

```mermaid
sequenceDiagram
    participant C as Caller (browser / Twilio)
    participant V as VoiceCall
    participant S as STT
    participant O as CallSession (Claude)
    participant T as TTS
    C->>V: PCM16 16 kHz (Twilio: mu-law 8 kHz, converted)
    V->>S: audio (Deepgram) / browser sends text itself
    S-->>V: interim / final transcript
    V->>O: handle_customer_text (queued, one turn at a time)
    O-->>V: streamed reply text
    V->>V: sentence chunker
    V->>T: one sentence at a time
    T-->>C: audio chunks (100 ms) + mark per sentence
    C-->>V: playback_mark (sentence played)
    Note over C,V: Caller speaks while agent talks -> clear_audio,<br/>recording cut, turn trimmed to the words heard
```

**Browser protocol (`/ws/call/{id}`).** Create the call with `POST /api/calls {"channel":"browser","start":false}`, connect, send `{"type":"start","stt":"server"|"browser","tts":"server"|"browser"}`, then stream binary PCM16 16 kHz mono.

| Direction | Message |
|---|---|
| client → server | binary audio; `speech_started`, `speech_ended`, `transcript_interim`, `transcript_final {text, confidence, language?}`, `text_input`, `barge_in {mark, played_ms?, played_chars?}`, `playback_mark {mark}`, `hangup` |
| server → client | `ready`, `state` (listening/thinking/speaking), `agent_text {mark, text, language}`, binary audio (4-byte LE mark + PCM16), `audio_end {mark, duration_ms}`, `speak {mark, text, language}` (browser TTS), `clear_audio`, `transcript_interim/final`, `lead_update`, `call_ended`, `error` |

**Barge-in sources:** client VAD (`speech_started`), server energy VAD (threshold doubled while the agent speaks, to ignore echo), Deepgram `SpeechStarted`, or an interim transcript of 2+ words. What the caller heard is worked out from acknowledged marks plus the played part of the current sentence (reported by the client, or estimated from elapsed time). If the LLM turn is still running, the trim is applied once the turn is saved, so details the caller gave in that turn are kept.

**Silence:** a watchdog fires `handle_silence` after `SILENCE_TIMEOUT_S` with no caller activity while listening; it never counts time the agent spends speaking or thinking.

**Latency:** each turn logs a `turn_latency` event (final transcript → first audio byte sent), shown in the call's events.

**Twilio:** `POST /api/twilio/voice` returns TwiML `<Connect><Stream>` to `/ws/twilio` with the call id as a parameter; `POST /api/twilio/status` records `NO_ANSWER` for no-answer/busy/failed. Outbound calls dial through the Twilio REST API when `channel=twilio`. Webhook signatures are checked against `PUBLIC_BASE_URL`. Phone calls need Deepgram plus Sarvam or ElevenLabs, since a phone has no browser to do recognition or speech.

---

## 16. Dashboard as built (Step 4)

A Next.js app in `frontend/` that talks to the backend from the browser (`NEXT_PUBLIC_API_URL`, default `http://localhost:8000`). Pages are client components inside Suspense boundaries, so the static shell prerenders and data loads in the browser; lists poll every 10–30 s and `/ws/live` pushes call events to the overview.

| Page | What it shows |
|---|---|
| Overview | Calls, qualification rate, average duration and response time, language switches, live calls; calls per day by result; outcomes, reasons calls didn't convert, languages, lead tiers; live activity feed; recent calls |
| Test call | Browser call simulator (below), with a live lead card, score breakdown, open clarifications and a change log |
| Calls | Filter by status, outcome, failure, language, direction. Detail: summary, stereo recording, transcript with language/intent/confidence/latency and cut-off marks, event log, lead, field changes, metrics |
| Leads | Filter by tier. Detail: fields (unconfirmed values flagged), score with matched rules and what is still worth asking, manual edit + re-score, change history, calls |
| Customers | Search. Detail: profile, long-term memories, leads, calls |
| Rules | JSON editor for the active rule set, dry run on a sample lead, save as a new version, activate any version |

**Test call page.** Creates a browser call (`start: false`), opens `/ws/call/{id}`, and runs:

- **Microphone:** `getUserMedia` with echo cancellation, an AudioWorklet resampling to 16 kHz PCM16 in 20 ms frames, streamed as binary for the recording and for server STT.
- **Recognition:** Deepgram on the server when a key is set, otherwise the browser's Web Speech API (`en-IN` or `hi-IN`, switchable mid-call), restarted automatically when Chrome stops it.
- **Agent voice:** server audio (Sarvam/ElevenLabs) scheduled gap-free with Web Audio, each sentence acknowledged with `playback_mark` when it has actually played; or the browser's `speechSynthesis` with a Hindi or Indian-English voice.
- **Barge-in:** three modes. "2+ words" uses recognized words and ignores text that matches what the agent just said (speaker echo), so it works on laptop speakers. "As soon as I speak" uses client VAD with an adaptive noise floor (threshold raised while the agent talks; headphones recommended). "Never". On barge-in the page stops playback at once and sends `barge_in` with the sentence and how much of it played; the unheard part is struck through in the transcript.
- **No microphone:** untick it and type; typed lines go through the same pipeline as speech.

Charts use a colour-blind-checked categorical palette in fixed order (light and dark), every chart has a table view, and status is never shown by colour alone.
