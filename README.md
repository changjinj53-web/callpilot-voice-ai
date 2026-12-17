# CallPilot — a voice AI host that actually answers the phone

**Twilio Voice AI Hackathon · Track 1: The Voice AI Agent**

CallPilot answers a restaurant's phone line, talks to the caller in real time, checks the
booking system, takes the reservation, texts the confirmation, and hands the call to a human
when it should. It runs on **Twilio ConversationRelay** (WebSocket, speech-to-text and TTS
handled by Twilio) with a FastAPI agent that streams tokens back as they are generated.

The whole thing runs with **no API keys**: a deterministic receptionist brain drives the same
tools the LLM path uses, so you can dial it, test it and judge it without signing up for
anything.

```
Caller ──▶ Twilio number ──▶ ConversationRelay ──ws──▶ CallPilot (FastAPI)
                                   ▲                        │
                                   └──── text tokens ◀──────┤ LLM + tool calls
                                                            ├─ availability engine
                                                            ├─ reservations (SQLite)
                                                            └─ SMS via Twilio
```

---

## Why this is not a chatbot with a phone number bolted on

| Phone-call reality | What CallPilot does |
| --- | --- |
| Callers interrupt mid-sentence | ConversationRelay `interrupt` frames cancel the in-flight generation, so stale tokens are never spoken. The read loop never blocks on the model. |
| Speech-to-text arrives in fragments | Interim `prompt` frames (`last: false`) are buffered and joined before the agent thinks. |
| Keypad presses matter | `dtmf` frames are handled: `0` reaches a human, `1` confirms, anything else is passed to the dialogue. |
| Silence feels broken | Every turn ends with a `last: true` frame — including the failure path. |
| Agents invent availability | The model may only name a time the `check_availability` tool returned; booking re-validates the slot inside the same transaction. |
| People say "just get me a person" | `escalate_to_human` ends the relay with `handoff: true`; the TwiML `action` URL dials the manager. |
| Someone will spam your webhook | Twilio signature validation on every HTTP webhook. |
| A model outage cannot take the line down | Provider errors fall back to the deterministic brain, mid-call, on the same call state. |

## Features

- **Real-time voice loop** — Twilio ConversationRelay (ElevenLabs / Amazon / Google TTS, Deepgram
  transcription), token streaming, barge-in, DTMF, handoff.
- **Reservation engine** — 8 tables × 90-minute turns, 30-minute seatings, overlap-aware capacity
  per seating (not naive per-slot counting), nearest-time snapping, service-window validation.
- **Tools the model calls** — `check_availability`, `book_reservation`, `find_reservation`,
  `cancel_reservation`, `send_sms`, `lookup_faq`, `escalate_to_human`, `end_call`.
- **Three LLM providers, one loop** — OpenAI-compatible (OpenAI, Groq, OpenRouter, vLLM, Ollama),
  Anthropic, Gemini. Tool-calling is normalised; the agent loop is provider-agnostic.
- **Offline simulator brain** — a slot-filling dialogue manager that calls the same tools. Used for
  `LLM_PROVIDER=simulator`, for the scripted demo, and as the runtime fallback.
- **SMS confirmation** — real Twilio REST when credentials exist, recorded dry run otherwise.
- **Visitor showcase at `/`** — demo video embed, a real reservation-call dialogue example,
  the eight tools and the ConversationRelay architecture, so a first-time visitor sees the
  product without needing the admin view.
- **Call records** — transcript, outcome, summary, barges-in and events per call, plus a
  server-rendered dashboard at `/admin`.
- **Guardrails** — the agent can only text the number on the line; it cannot book past 120 days,
  outside service hours, or above the party limit; signatures fail closed when a token is configured.
- **47 tests** — protocol, tools, capacity maths, provider translation, TwiML, signatures. No network.

---

## Architecture

```mermaid
flowchart LR
    subgraph Phone
        C[Caller]
    end

    subgraph Twilio
        N[Voice number]
        CR[ConversationRelay<br/>STT + TTS + barge-in]
    end

    subgraph CallPilot["CallPilot (FastAPI, one container)"]
        WH["POST /twilio/voice<br/>TwiML: &lt;Connect&gt;&lt;ConversationRelay&gt;"]
        WS["/ws<br/>RelaySession"]
        BRAIN{{Brain<br/>simulator | OpenAI | Anthropic | Gemini}}
        TOOLS[[Tool registry]]
        AVAIL[Availability engine]
        DB[(SQLite<br/>reservations · calls · outbox)]
        DASH["/ showcase · /admin dashboard · /api/*"]
    end

    subgraph Providers
        LLM[LLM API]
        SMS[Twilio SMS API]
        MGR[Manager phone]
    end

    C -->|dials| N --> WH
    N --> CR
    CR <-->|"setup · prompt · interrupt · dtmf<br/>⇄ text tokens"| WS
    WS --> BRAIN
    BRAIN -->|tool calls| TOOLS
    TOOLS --> AVAIL --> DB
    TOOLS --> SMS
    BRAIN -.->|tool-calling loop| LLM
    WS -->|"end handoff:true"| CR
    CR -->|Connect action| MGR
    DB --> DASH
```

### Call lifecycle

```mermaid
sequenceDiagram
    participant C as Caller
    participant T as Twilio ConversationRelay
    participant A as CallPilot /ws
    participant L as Brain (LLM or simulator)
    participant D as Store + tools

    C->>T: "Hi, a table for two tomorrow at six"
    T->>A: {"type":"prompt","voicePrompt":"...","last":true}
    A->>L: respond(utterance)
    L->>D: check_availability(date, party_size, 18:00)
    D-->>L: {"requested_time_available": true, ...}
    L-->>A: "I can seat 2 tomorrow at 6 PM. Shall I book that?"
    A-->>T: {"type":"text","token":"I can seat 2 ..."}
    A-->>T: {"type":"text","token":"","last":true}
    C->>T: (interrupts) "Actually make it four"
    T->>A: {"type":"interrupt","utteranceUntilInterrupt":"Actually make"}
    A->>A: cancel in-flight task, keep what was heard
    A->>L: respond("Actually make it four")
    Note over L,D: book_reservation(name, phone, date, time, party) → CP-4K7Q + SMS
    L-->>A: "You're all set ... code C P dash 4 K 7 Q"
    A-->>T: text tokens … {"last":true}
```

### Files

```
app/
  main.py          FastAPI app, Twilio webhooks, /ws, demo API, dashboard
  relay.py         ConversationRelay protocol: setup/prompt/interrupt/dtmf → text tokens
  conversation.py  per-call state: history, transcript, tool context
  agent/
    base.py        Brain protocol + factory (provider vs simulator)
    simulator.py   rule-based receptionist (no API key)
    llm.py         tool-calling loop, markdown stripping, fallback
    prompts.py     the spoken-word system prompt
  llm/             openai_compat.py · anthropic.py · gemini.py · factory.py
  tools.py         tool schemas + handlers, SMS sender
  availability.py  service window, table turns, overlap-aware capacity
  store.py         SQLite: reservations, calls, outbox, events
  twiml.py         TwiML builders (Connect / handoff)
  security.py      X-Twilio-Signature validation
scripts/simulate_call.py   talk to the agent from a terminal
tests/                     47 tests, no network required
```

---

## Quick start (no Twilio, no keys)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1. Talk to it in a terminal — scripted demo call
python scripts/simulate_call.py

# 2. Or type your own lines
python scripts/simulate_call.py --interactive --reset

# 3. Run the server and open the dashboard
python -m app            # http://localhost:8000
```

```bash
# 4. Tests
pip install -r requirements-dev.txt
pytest
```

`scripts/simulate_call.py` prints a full conversation:

```
Caller  > Hi, I'd like to book a table for two tomorrow at six pm.
CallPilot > I can seat 2 on Friday, December 11 at 6 PM. Shall I book that?
Caller  > Yes, that sounds good.
CallPilot > Great. What name should I put on the reservation?
Caller  > It's Changjin Jung.
CallPilot > I'll send the confirmation to the number you're calling from, ending 3084. Is that the best number?
Caller  > Yes, use this number.
CallPilot > You're all set: a table for 2 on Friday, December 11 at 6 PM, under Changjin Jung.
            Your confirmation code is C P dash 6 L H X. ...
```

## Connect a real phone number

1. **Expose the service**

   ```bash
   ngrok http 8000
   ```

2. **Configure**

   ```bash
   cp .env.example .env
   # PUBLIC_BASE_URL=https://<your-subdomain>.ngrok.app
   # TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_PHONE_NUMBER (for SMS)
   ```

   `PUBLIC_BASE_URL` is optional: the webhook derives the public origin from the request, so a
   fresh ngrok host works without editing `.env`. Set it when you deploy behind a proxy that
   rewrites headers.

3. **Point the number at the webhook** — Twilio Console → Phone Numbers → your number →
   *A call comes in* → Webhook → `https://<host>/twilio/voice` → HTTP POST.

4. **Call it.** ConversationRelay opens `wss://<host>/ws`, plays the welcome greeting, and streams
   the caller's speech to the agent.

5. **Optional: a human to hand off to** — set `MANAGER_PHONE`; `handoff:true` makes Twilio dial it
   from the `<Connect action>` URL.

### Using a real LLM

```bash
LLM_PROVIDER=openai      LLM_MODEL=gpt-4o-mini          LLM_API_KEY=sk-...
LLM_PROVIDER=anthropic   LLM_MODEL=claude-sonnet-4-5    LLM_API_KEY=sk-ant-...
LLM_PROVIDER=gemini      LLM_MODEL=gemini-2.5-flash     LLM_API_KEY=...
# Local model, no key needed:
LLM_PROVIDER=openai LLM_BASE_URL=http://localhost:11434/v1 LLM_MODEL=llama3.1 LLM_API_KEY=ollama
```

If the key is missing or the provider fails mid-call, CallPilot falls back to the simulator brain
for that turn — the caller never hears dead air.

---

## API

| Method | Path | What it does |
| --- | --- | --- |
| `POST` | `/twilio/voice` | Incoming-call webhook → TwiML with `<ConversationRelay>` (signature-checked) |
| `POST` | `/twilio/handoff` | `<Connect action>` → dials `MANAGER_PHONE` after `handoff:true` |
| `WS` | `/ws` | ConversationRelay socket |
| `GET` | `/health` | Brain, business, bookings today, relay readiness |
| `GET` | `/api/availability?date=YYYY-MM-DD&party_size=2` | Free seatings for a date |
| `GET` | `/api/reservations?date=YYYY-MM-DD` | Bookings for a date |
| `GET` | `/api/calls` · `/api/calls/{call_sid}` | Recent calls; one call with transcript + events |
| `GET` | `/api/outbox` | Texts the agent tried to send |
| `GET` | `/` | Visitor showcase: demo video, call dialogue example, tools overview |
| `GET` | `/admin` | Dashboard: today's tables, recent calls, outbox |

```bash
curl localhost:8000/api/availability?date=2026-12-11\&party_size=4
{"date":"2026-12-11","party_size":4,"service_hours":["17:00","21:30"],
 "available":[{"time":"17:00","free_tables":8}, ...]}
```

## How availability actually works

A table is held for `TABLE_TURN_MINUTES` (90). A booking at 18:00 therefore occupies its table
through 19:30, so a party of two at 18:00 blocks the 18:30 and 19:00 seatings but frees the table
again at 19:30. Capacity is counted per seating by summing the tables used by every overlapping
turn, and parties larger than a table's seats (`SEATS_PER_TABLE`) need more than one table:

```python
def occupancy(reservations, settings, start):
    end = start + timedelta(minutes=settings.table_turn_minutes)
    return sum(
        tables_needed(r.party_size, settings)
        for r in reservations
        if r.start() < end and start < r.end(settings.table_turn_minutes)
    )
```

`book_reservation` re-checks the slot before inserting, and the confirmation code is unique by
construction (`CP-` + 4 characters, retried on collision).

## Latency and streaming

- The relay **never** awaits the model in the read loop: `prompt` starts a task, so `interrupt`
  and `dtmf` frames are read immediately.
- The final answer is chunked into small speakable groups (`chunk_text`) and pushed as
  `{"type":"text","token":…,"last":false}` frames with `interruptible: true`, then closed with
  `last:true`. On a real line, ConversationRelay starts speaking the first token while the rest is
  still being produced.
- `TOKEN_DELAY_MS` (default 18 ms) paces the chunks so the demo sounds like natural streaming;
  set it to 0 in tests.
- Provider latency is logged per turn (`first_token_ms`, `total_ms`). With the simulator the first
  token leaves in single-digit milliseconds; with gpt-4o-mini tool-calling typically adds
  700–1200 ms once per tool call, which is why the prompt forbids unnecessary tool calls.

## Privacy and safety

- Webhooks are signature-validated (`VALIDATE_TWILIO_SIGNATURE=1`, fails closed when
  `TWILIO_AUTH_TOKEN` is set).
- `send_sms` refuses any number that is not the caller's own — a prompt-injected model cannot text
  a third party.
- The model cannot invent inventory: it only speaks times returned by the availability tool, and
  booking is re-validated in the store.
- Call transcripts, summaries and events stay in your SQLite file; nothing is sent anywhere except
  the LLM provider you configure and Twilio.
- No secrets in the repo. `.env` is git-ignored; `.env.example` documents every variable.

## Tests

```
47 passed in 1.7s
```

| File | Covers |
| --- | --- |
| `test_availability.py` | service window, table turns, overlap, capacity, snapping |
| `test_tools.py` | booking, full-slot refusal, SMS guardrail, FAQ, cancel, summary |
| `test_simulator_dialogue.py` | full booking dialogue, alternatives, cancel, escalation |
| `test_relay.py` | real WebSocket call flow, interim buffering, barge-in cancellation, DTMF handoff |
| `test_llm_agent.py` | tool-calling loop, booking via model, markdown stripping, fallback, step cap |
| `test_providers.py` | OpenAI / Anthropic / Gemini request and response translation |
| `test_twiml_security.py` | TwiML shape + escaping, Twilio's documented signature vector |
| `test_api.py` | health, availability API, webhook, signature enforcement, dashboard |

Everything runs offline: provider HTTP calls and Twilio SMS are stubbed or recorded as dry runs.

## Judging guide

1. `pytest` — 47 tests pass with no keys.
2. `python scripts/simulate_call.py` — hear the reservation flow work end to end.
3. `python -m app` then `/` (showcase) and `/admin` — see the booking the call created, the SMS
   body that was composed, and the call summary.
4. Read the protocol handling in `app/relay.py` and the tool loop in `app/agent/llm.py` for the
   real-time mechanics.
5. `DEMO_SCRIPT_3MIN.md` — the exact 3-minute video script, including the live-call cold open.

## What's next

- Calendar-aware slots (table combinations for large parties) and a staff-side hold queue.
- Real streaming from the provider (SSE → relay tokens) to shave the first-token time further.
- Number masking + warm transfer with a spoken handoff note.
- Postgres for multi-venue deployments; per-venue prompt packs.
- A weekly "call insights" digest built from the summaries already stored per call.

## License

MIT — see [LICENSE](LICENSE).
