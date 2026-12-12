# Multilingual AI Voice Agent

An AI sales agent that handles inbound and outbound calls in **English, Hindi and Hinglish**. It qualifies leads, copes with changes, contradictions and off-topic questions mid-call, and records everything for an analytics dashboard.

Design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

| Step | Status |
|---|---|
| 1. Architecture, schema, flow diagrams | Done |
| 2. Backend APIs, database, qualification engine, LLM brain, memory, contradiction handling | **Done** (text mode) |
| 3. Voice pipeline (STT/TTS, WebSocket audio, barge-in, silence timers, Twilio) | **Done** |
| 4. Dashboard + browser Test Call page | **Done** |
| 5. 20-scenario suite, demo script, public deployment | **Done** |

## Backend setup (Windows PowerShell)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
```

Add your Anthropic API key to `backend/.env` as `ANTHROPIC_API_KEY=...` (create one at platform.claude.com, under Settings > API keys). Without a key, `BRAIN_MODE=auto` checks for a local **Ollama** server (`OLLAMA_MODEL=qwen2.5:7b` at `http://127.0.0.1:11434`) as a backup brain, and falls back to the **offline rule-based brain** if neither is available.

Run the API (from `backend/`):

```powershell
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

- Interactive API docs: http://localhost:8000/docs
- Health and which brain is active: http://localhost:8000/health

Tables are created automatically on first start. For production, or for PostgreSQL, set `AUTO_CREATE_TABLES=false` and use migrations:

```powershell
.venv\Scripts\alembic upgrade head
```

## Talk to the agent (text mode)

With the server running, in a second terminal from `backend/`:

```powershell
.venv\Scripts\python scripts\chat.py --debug
```

`--debug` shows, after each reply, the detected language, the intent, every field change (initial / update / contradiction / correction) and the live lead score. During the call you can also type:
- `/silence`: simulate a silence timeout
- `/barge <words heard>`: simulate interrupting the agent
- `/end`: hang up

Use `--phone +91...` to call again as the same customer: the agent greets them by name and remembers the earlier call.

Try this to see the advanced challenge in action: give a budget, then a different budget ("my budget is 80 lakh"), then answer the clarification. Or say "Actually, I want a 3BHK instead", or ask about cricket.

## Dashboard (Step 4)

Needs Node.js 20 or newer. With the backend running, in a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:3000. The backend address defaults to `http://localhost:8000`; to change it, copy `frontend/.env.example` to `frontend/.env.local` and edit `NEXT_PUBLIC_API_URL`.

- **Test call**: talk to the agent with your microphone (Chrome or Edge), or type. Watch the lead fill in, the score change, and clarifications open and close live. Use headphones if you pick "interrupt as soon as I speak".
- **Overview, Calls, Leads, Customers**: results, transcripts, recordings, summaries, change history, memories.
- **Qualification rules**: edit the scoring JSON, test it on a sample lead, save and activate a new version.

To fill an empty dashboard with six example calls (run from `backend/` while the server is up):

```powershell
.venv\Scripts\python scripts\seed_demo.py
```

## The salesperson and the business

The demo business is **Horizon Realty**, a residential real-estate developer selling apartments (1BHK to 4BHK, ₹35 lakh to ₹3 crore) and villas (from ₹1.5 crore) in Pune, Mumbai and Bengaluru. The agent qualifies callers and books a callback with a property expert. Change it in `backend/.env`: `COMPANY_NAME`, `BUSINESS_CONTEXT` (what you sell; the agent only states facts from it), and the scoring rules on the dashboard's Qualification rules page.

How the agent decides things:
- **Intent** is read from meaning in context (Claude), so "abhi busy hoon" is a callback request and "chalo dekhte hain" after a price is hesitation. The offline brain without a key only matches phrases.
- **Interest is never asked.** It is judged from behaviour and re-judged every turn: buying within about 3 months, asking to visit or about availability and loans, and agreeing to a callback push it up; "just exploring", a year-plus horizon or hedging push it down.
- **Callback times** are resolved against today's date and weekday, spoken naturally ("tomorrow, Monday the 14th, at 5 PM" / "kal shaam 5 baje"), and must be in the future and within `CALLBACK_START_HOUR`-`CALLBACK_END_HOUR` (default 9 AM to 8 PM), or the agent asks for another time.

`AGENT_GENDER=female` (Priya) or `male` (Arjun) sets the agent's voice and its Hindi grammar. Voices, most natural first:

| Voice | Female | Male | Needs |
|---|---|---|---|
| Sarvam Bulbul v3 (best for Hindi/Hinglish) | ishita | shubh | `SARVAM_API_KEY` |
| ElevenLabs, model `eleven_v3_conversational` | Anjali (native Indian, Voice Library) | Raju (native Indian, Voice Library) | `ELEVENLABS_API_KEY` (paid plan for library voices) |
| Browser, free | Edge: Neerja / Swara (natural) | Edge: Prabhat / Madhur (natural) | Microsoft Edge recommended |

Use a native Indian voice for Hindi: American voices pronounce the words but with a foreign accent. A Voice Library voice is added to your ElevenLabs account on first use (8-13 s), so the backend speaks one word at startup to have it ready. Pick another with `ELEVENLABS_VOICE_ID`.

With no key, use **Microsoft Edge** for the Test Call page: its "Online (Natural)" Indian voices sound human. Chrome's built-in voices are flatter and it has no male Hindi voice.

## Voice (Step 3)

Voice calls run over a WebSocket; try them from the dashboard's Test call page. With no keys set, the browser does both recognition and speech (Chrome or Edge), so a demo costs nothing. For better Hindi voices and phone calls, add keys to `backend/.env`:

| Setting | What it enables |
|---|---|
| `DEEPGRAM_API_KEY` | Server-side streaming STT (nova-3, English/Hindi code-switching). Needed for Twilio |
| `SARVAM_API_KEY` | Indian-accent TTS in Hindi and English (Bulbul). Needed for Twilio, or use ElevenLabs |
| `ELEVENLABS_API_KEY` | Alternative or fallback TTS |
| `TWILIO_*`, `PUBLIC_BASE_URL` | Real phone calls (see below) |

`GET /health` shows which STT, TTS and brain are active. Recordings go to `backend/storage/recordings/`.

**Real phone calls (optional).** Run `ngrok http 8000`, set `PUBLIC_BASE_URL` to the https address, and set the Twilio number's "A call comes in" webhook to `POST {PUBLIC_BASE_URL}/api/twilio/voice`. For outbound calls, `POST /api/calls/outbound {"customer_phone": "+91...", "channel": "twilio"}` dials through Twilio. A trial account can only call verified numbers.

## Tests

```powershell
.venv\Scripts\python -m pytest
```

**Scenario suite:** [backend/tests/scenarios](backend/tests/scenarios/README.md) has 20 scripted calls (one JSON file each), from the happy path to silence, barge-in, contradictions, memory across calls and the male persona. Run them alone with `.venv\Scripts\python -m pytest tests\test_scenarios.py -v`. The demo video script is [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md).

The tests run on the offline brain and a temporary SQLite database, with no keys or network needed. They cover the engine, the normalizers, the voice pipeline (audio conversion, VAD, chunker, recorder, Deepgram against a fake server, Sarvam and ElevenLabs against mocked HTTP, full calls over the browser WebSocket and the Twilio media stream: barge-in, silence, dropped calls, signature checks), contradiction handling, the Claude request shape (against a fake client), and full API conversations: happy path, language switching, requirement change, contradiction (resolved and dodged), off-topic, not interested, escalation, silence timeout, unclear audio, barge-in, returning customer, LLM failure and recovery, rules, and analytics.

## Going live (public link)

Public mode turns on when `ADMIN_PASSWORD` is set in `backend/.env`:

- **Anyone** can open the site and make a browser test call. Each visitor gets a private identity tied to their browser, so the agent remembers them but they can't look up anyone else. Visitors can't see the dashboard, transcripts or recordings.
- **You** sign in with `ADMIN_PASSWORD` (on the home page) to see the dashboard, calls, leads, recordings and rules. API docs (`/docs`) are switched off.
- **Limits:** visitor calls per IP per hour (8), calls at once (4), call length (5 minutes), text per turn (400 characters), and a daily ElevenLabs/Sarvam character budget (40,000), after which calls use the browser's own voice. All configurable in `backend/.env`; see `.env.example`.

Run it in production mode (three terminals, from the project folder):

```powershell
cd backend; .venv\Scripts\python -m uvicorn app.main:app --port 8000
```

```powershell
cd frontend; npm run build; npm run start -- -p 3000
```

```powershell
node frontend\scripts\serve.mjs
```

`serve.mjs` puts both behind one address, http://127.0.0.1:8080 (`/api`, `/ws` and `/health` go to the backend, everything else to the site). Publish that one address:

```powershell
cloudflared tunnel --url http://127.0.0.1:8080
```

It prints a free `https://<random>.trycloudflare.com` link. HTTPS matters: browsers only allow the microphone on secure pages. The link works while this PC, the three servers and the tunnel are running, and changes each time the tunnel restarts. For a permanent address, use a named Cloudflare tunnel on your own domain, or host the same three processes on a server.

## API overview

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/calls` | Create (and by default start) a call; returns the greeting |
| POST | `/api/calls/outbound` | Outbound call to a phone number |
| POST | `/api/calls/{id}/turns` | Customer says something: returns the reply, field changes, score, pending clarifications |
| POST | `/api/calls/{id}/silence` | Silence timeout: reprompt, or end with `SILENCE_TIMEOUT` |
| POST | `/api/calls/{id}/barge-in` | Customer interrupted; only `heard_text` was heard |
| POST | `/api/calls/{id}/end` | Hang up (`hangup` / `dropped` / `no_answer`); returns the summary |
| GET | `/api/calls`, `/api/calls/{id}` | List with filters; detail with transcript, events, field changes |
| GET | `/api/calls/{id}/recording` | Stereo WAV recording (caller left, agent right) |
| GET/POST/PATCH | `/api/customers[/{id}]` | Customers with long-term memories |
| GET/PATCH | `/api/leads[/{id}]`, POST `/api/leads/{id}/rescore` | Leads, change history, manual edits |
| GET/POST | `/api/rules`, `/api/rules/active`, `/api/rules/{id}/activate`, `/api/rules/validate` | Versioned qualification rules + dry run |
| GET | `/api/analytics/overview`, `/api/analytics/timeseries` | Dashboard KPIs |
| WS | `/ws/live` | Live events for the dashboard |
| WS | `/ws/call/{id}` | Browser voice call (protocol in ARCHITECTURE.md section 15) |
| POST | `/api/twilio/voice`, `/api/twilio/status` | Twilio webhooks (inbound calls, answer URL, call status) |
| WS | `/ws/twilio` | Twilio Media Streams audio |
