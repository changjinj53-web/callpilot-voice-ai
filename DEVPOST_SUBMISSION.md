# Devpost submission — copy/paste text

**Title:** CallPilot — a voice AI host that actually answers the phone

**Elevator pitch (one line):**
CallPilot answers a restaurant's line, books the table, texts the confirmation, and hands the
caller to a human — on Twilio ConversationRelay, with barge-in and real availability checks.

**Track:** The Voice AI Agent (Track 1)

**Links**
- GitHub: https://github.com/changjinj53-web/callpilot-voice-ai
- Demo video: (YouTube URL)
- Try the agent without a phone: `python scripts/simulate_call.py`

---

## Testing access (the form's "try it out" field)

**Option A — dial the agent (no login, no setup for judges)**

> Phone number: **(to be added before submission)** — call it and say *"a table for two tomorrow at
> six"*. Press `0` at any time to reach a person.

**Option B — run it locally in two commands (works today, no accounts)**

```bash
git clone https://github.com/changjinj53-web/callpilot-voice-ai && cd callpilot-voice-ai
pip install -r requirements-dev.txt
python scripts/simulate_call.py     # full booking conversation, no Twilio number, no API key
python -m app                        # dashboard + API at http://localhost:8000
```

Both paths run the same brain, tools and booking engine as the phone line, so Option B reproduces
what judges hear on a call. No login or credentials are needed for either path.

---

## Inspiration

Every small restaurant loses bookings the same way: nobody can answer the phone during service.
The owner is carrying plates, the phone rings out, and the caller books somewhere else. The
existing "AI receptionist" products either sound like a menu tree or confidently invent a table
that does not exist.

We wanted to build the smallest honest thing: an agent that picks up instantly, sounds human,
knows the real booking sheet, and knows when to stop talking and hand the call to a person. Twilio
ConversationRelay made the voice half of that possible without building a media pipeline, so we
spent our time on the half that actually decides whether the call succeeds — the conversation and
the tools behind it.

## What it does

CallPilot is a voice host for a restaurant's phone line.

- It answers with a short greeting and handles the caller in real time — no menus, no "press 1".
- **Reservations:** it collects party size, date and time, checks the real availability model, offers
  the nearest free seatings when the requested one is taken, confirms the details, and books.
- **Confirmation by SMS:** it reads the code aloud ("C P dash 4 K 7 Q") and texts the details to the
  calling number.
- **Questions:** hours, address and directions, parking, menu and prices, private rooms, allergies,
  children — answered from the venue's own facts, not the model's imagination.
- **Changes and cancellations:** looked up by confirmation code or by caller ID.
- **Escalation:** "let me speak to a person", a party too large for the online limit, or a complaint
  ends the relay with `handoff: true` and Twilio dials the manager.
- **Barge-in:** if the caller talks over it, the current answer is cancelled immediately and the new
  question is answered — the agent does not finish its old sentence.
- **Keypad:** 0 reaches a human, 1 confirms, other digits go to the dialogue.
- **After the call:** a transcript, an outcome (`booked`, `info_only`, `cancelled`, `escalated`) and a
  one-paragraph summary are stored, with barge-ins and tool events, and shown on a small dashboard.

Everything works with **no API keys**: an offline brain runs the same tools, so judges and
reviewers can exercise the whole system without a Twilio number or an LLM account.

## How we built it

**Voice layer — Twilio ConversationRelay.** The number's webhook returns TwiML with
`<Connect><ConversationRelay url="wss://…/ws" …>`. ConversationRelay handles speech-to-text (Deepgram
nova-3), text-to-speech (ElevenLabs), turn detection and barge-in, and talks to us over a WebSocket:

```
inbound : setup · prompt · interrupt · dtmf · error
outbound: {"type":"text","token":…,"last":false,"interruptible":true} … {"last":true}
          {"type":"end","handoff":true|false}
```

`app/relay.py` is deliberately small and explicit:

- `prompt` frames with `last:false` are buffered and joined; only the final utterance is answered.
- Each answer runs as a task, **never inline in the read loop**, so `interrupt` and `dtmf` frames are
  read while the agent is speaking. An `interrupt` bumps a generation id and cancels the task, so
  tokens already queued for a stale turn are never sent.
- Every turn closes with a `last:true` frame, including the error path.

**Agent — one tool loop, three providers.** `app/agent/llm.py` runs a bounded tool-calling loop over a
normalised `ChatProvider` interface. OpenAI-compatible (OpenAI, Groq, OpenRouter, vLLM, Ollama),
Anthropic and Gemini adapters translate the same internal message format, so switching models is one
environment variable. The system prompt is written for speech: two sentences, no markdown, read codes
letter by letter, never state a time the tool did not return, confirm the caller ID instead of asking
for the number twice, and summarise the call before hanging up.

**Offline brain.** `app/agent/simulator.py` is a small slot-filling dialogue manager (intent + party
size + date + time parsing, FAQ matching, confirm-then-book) that calls the same tool functions. It is
what runs when `LLM_PROVIDER=simulator`, what makes the scripted demo and 47 tests possible offline,
and what the service falls back to if a provider errors mid-call.

**Booking model.** SQLite stores reservations, outbox texts, calls and events. Availability is not a
per-slot counter: a table is held 90 minutes, so a 6 pm booking blocks the 6:30 and 7 pm seatings and
frees the table at 7:30. Capacity per seating sums the tables used by every overlapping turn, and
parties bigger than one table's seats consume more than one table. `book_reservation` re-validates the
slot inside the store before inserting and allocates a unique `CP-XXXX` code.

**Safety.** Twilio `X-Twilio-Signature` is verified on every webhook (fails closed when an auth token
is configured). `send_sms` refuses any number that is not the caller's own. Dates are limited to today
+ 120 days, times snap to the service window, and party size is capped.

**Stack:** Python 3.12, FastAPI, Uvicorn, httpx, SQLite, Twilio ConversationRelay + Programmable Voice +
SMS. No frontend framework; the dashboard is server-rendered HTML.

## Challenges we ran into

- **Barge-in is a cancellation problem, not a UI problem.** Our first version awaited the model inside
  the socket's read loop, so Twilio's `interrupt` frame sat in the buffer until the agent finished
  talking. Moving generation into a task fixed it, but then late tokens from the cancelled task could
  still be written to a socket that had moved on. We ended up with a monotonic generation id checked
  before every frame.
- **Interim transcripts.** With `last:false` frames the agent answered half-sentences. Buffering until
  `last:true` and joining the fragments produced noticeably better replies on long numbers and names.
- **Slots are not independent.** Counting free tables per 30-minute slot double-booked the same table
  for a 90-minute turn. Modelling occupancy over the turn interval made the 6 pm/6:30 pm/7 pm block
  behave like a real dining room.
- **The model wants to be helpful more than correct.** It offered "6:30 is free" without checking.
  Declaring that availability may only come from the tool result, and re-validating at booking time,
  fixed both the hallucination and the race.
- **Speech output.** Markdown, bullet lists and "CP-4K7Q" were read badly. We strip formatting, and
  the prompt asks for codes letter by letter with "dash" — small thing, huge difference on a call.

## Accomplishments that we're proud of

- A **complete call** — greeting, availability, booking, SMS, summary — that a judge can run in one
  command with no accounts, and the same code path on a real phone number.
- **Barge-in that actually stops the sentence**, verified by a test that interrupts mid-stream and
  asserts no closing frame is sent for the cancelled turn.
- **Provider-neutral tool calling** for OpenAI-compatible, Anthropic and Gemini APIs in one loop, with
  prompt/response translation covered by tests.
- **47 tests, no network**, running in under two seconds — including Twilio's own documented signature
  vector and a real ASGI WebSocket call flow.
- **Graceful degradation everywhere**: no key → simulator; provider error → simulator for that turn;
  missing Twilio credentials → SMS recorded as a dry run instead of crashing a live call.

## What we learned

- Voice UX is mostly *latency and turn-taking*. The best-sounding model loses to the one that starts
  speaking 400 ms sooner and stops when interrupted.
- The tools are the product. Once availability, booking and escalation were real, the conversation
  wrote itself; before that, every prompt tweak was cosmetic.
- A deterministic path is not a fallback — it is how you test a probabilistic system. Being able to run
  the same dialogue with and without an LLM caught several bugs that only existed in one of them.

## What's next

- Token streaming straight from the provider into the relay (instead of chunking a completed answer)
  to cut first-token latency further.
- Warm transfer with a spoken handoff note, so the manager hears the summary before the caller does.
- Table combinations for larger parties, deposit links for no-show protection, and a staff hold queue.
- Postgres + per-venue prompt packs for multi-location restaurants, and a weekly insight digest built
  from the summaries already stored per call.
- Korean-first prompt pack and TTS voice for the Seoul market we built it in.

## Built With

`python` · `fastapi` · `uvicorn` · `httpx` · `sqlite` · `pydantic` · `twilio-conversationrelay` ·
`twilio-programmable-voice` · `twilio-sms` · `elevenlabs` · `deepgram` · `openai` · `anthropic` ·
`gemini` · `pytest`

## Testing instructions

Nothing is required beyond Python 3.11+.

```bash
git clone https://github.com/changjinj53-web/callpilot-voice-ai
cd callpilot-voice-ai
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

pytest                                  # 47 tests, offline, ~2 s
python scripts/simulate_call.py         # scripted demo call (no keys, no phone)
python scripts/simulate_call.py -i      # type your own lines
python -m app                           # dashboard + API at http://localhost:8000
```

Then, with no Twilio number:

```bash
curl localhost:8000/api/availability?date=$(date -d tomorrow +%F)\&party_size=4
curl localhost:8000/api/calls
curl localhost:8000/twilio/voice         # the exact TwiML a call would receive
```

To test with a real number: `ngrok http 8000`, put the ngrok URL in `PUBLIC_BASE_URL` (optional),
set the number's voice webhook to `https://<host>/twilio/voice`, and call it. Set `LLM_PROVIDER` +
`LLM_API_KEY` to compare the LLM brain with the offline one. `MANAGER_PHONE` makes escalation dial a
real handoff target.

**What to try on the call:** book a table for two tomorrow at 6 pm; interrupt mid-sentence with
"actually make it four"; ask for a time that is already full to hear the alternatives; ask about
parking; ask for "a real person"; press 0.

---

## Requirement checklist (Devpost "What to submit")

| # | Requirement | Status in this repo |
| --- | --- | --- |
| 1 | Working voice agent on ConversationRelay / Agent Connect / Media Streams | ✅ ConversationRelay: `app/relay.py`, `app/twiml.py` |
| 2 | Text description: what it does, who it's for, how it uses Twilio | ✅ This document |
| 3 | Public repo with an open-source license visible at the top | ⏳ MIT `LICENSE` committed; public push pending repo creation |
| 4 | Demo video under 3 minutes, public on YouTube | ⏳ Script ready in `DEMO_SCRIPT_3MIN.md` |
| 5 | Phone number judges can dial (or hosted trigger + credentials) | ⏳ Twilio number + public host; see "Testing access" (local path works today) |
| 6 | Optional architecture write-up | ✅ README: two Mermaid diagrams + "How availability actually works" |
