# 3-minute demo video — shooting script

**Rules this script is built for**
- Total runtime **under 3:00**, hard cap 3:00.
- A **real phone call starts in the first 10–15 seconds**. No logo intro, no title card, no "hi I'm…".
- Judges should hear the product before they hear about it.
- One continuous story: book → interrupt → confirm → text arrives → dashboard → 20-second "how".

**Format:** 1080p+, screen recording of the laptop + a second camera angle of the phone on a stand
(optional but it sells "this is a real call"). Captions on. No music under dialogue.

---

## Pre-flight (10 minutes before recording)

| Check | How |
| --- | --- |
| Server running with a real key | `LLM_PROVIDER=openai LLM_API_KEY=… python -m app` |
| Tunnel up | `ngrok http 8000` → put the host in `PUBLIC_BASE_URL` (optional, it self-derives) |
| Twilio number webhook | Console → number → Voice → `https://<host>/twilio/voice` POST |
| Phone on Do Not Disturb, full volume, screen mirroring ready | ring tone audible in the recording |
| Clean booking sheet | `curl localhost:8000/api/reservations?date=<tomorrow>` — empty, or delete the demo DB |
| Recorder | 1920×1080, 30 fps, mic tested, notifications off, browser with only two tabs |
| Rehearse the call twice | the agent's answers vary; know the beats, not the words |
| SMS visible | phone's Messages app open in the last shot, or a second phone to film |

If the network is flaky: record the **offline** version (`python scripts/simulate_call.py`) as a
backup clip, and keep the live-call cold open if it worked. Do not fake a call with a screen of a
transcript.

---

## Beat sheet

### 0:00–0:15 — Cold open: the phone is ringing (live call)

**On screen:** split screen — phone in hand, number dialed, "Calling Hanok Grill"; laptop showing the
dashboard with "No calls yet today".

**Audio (real call, no voice-over):**
> **Aria:** "Thanks for calling Hanok Grill. I'm Aria, the virtual host. I can book a table, check
> availability, or answer questions. How can I help?"
> **Caller:** "Hi — a table for two tomorrow at six?"

**Cut to:** the reservation row appearing on the dashboard. Do not talk over the first exchange.
That silence is the pitch: a phone was answered in under a second.

### 0:15–0:30 — Make it human: interrupt it

**On screen:** the same call, phone still in frame, waveform of the agent speaking.

**Caller (talk over the agent):** "Actually — sorry — make it four."

**Voice-over (start after the agent reacts):**
> "That's barge-in. ConversationRelay tells us the caller interrupted; we cancel the in-flight answer
> and answer the new question. The agent never finishes a sentence nobody is listening to."

### 0:30–1:00 — The booking, without invented availability

**Caller:** "Four people, tomorrow at six."
**Aria:** "6 PM is taken for four. I have 5:30, 7 or 7:30 open. Which works best?"
**Caller:** "Seven thirty."
**Aria:** "I can seat four tomorrow at 7:30 PM. Shall I book that?"
**Caller:** "Yes. Jung."
**Aria:** "I'll text the confirmation to the number you're calling from, ending 084. Is that right?"
**Caller:** "Yes."
**Aria:** "You're all set… your confirmation code is C P dash…"

**Voice-over while it books:**
> "The model can only say a time the availability tool returned. Booking re-checks the same slot in
> the database before it writes — the 6 pm table it tried first was blocked by a 90-minute turn, not a
> fake calendar."

### 1:00–1:15 — The text arrives, and the summary exists

**On screen:** phone's Messages app — the SMS with party size, time, code. Then laptop: `/` dashboard,
booking row, then `GET /api/calls/{sid}` with the transcript, `outcome: booked`, barge-in event, and
the one-paragraph summary.

**Voice-over:**
> "The confirmation text is real — Twilio SMS, sent only to the caller's number. After the call, the
> transcript, the outcome and a summary are already written for the owner."

### 1:15–1:45 — The part judges care about: escalation and questions

**On screen:** second short call, or fast-cut clips of the same call (label them "same number, second
call" — never imply they are continuous).

**Caller:** "What's parking like? … And can I talk to a real person?"
**Aria:** "There's valet at the entrance, five thousand won… The manager is with another guest — I'll
have them ring you back on the number you're calling from."
**On screen:** the TwiML `<Connect action>` dialing `MANAGER_PHONE`, or the `end handoff:true` frame in
the logs.

**Voice-over:**
> "Questions come from the venue's own facts. Escalation isn't a promise — the relay ends with
> handoff true and Twilio dials the manager."

### 1:45–2:15 — How it's built (one diagram, no bullet walls)

**On screen:** the Mermaid diagram from the README, revealed in three pieces: `number → ConversationRelay → /ws`,
then `brain → tools → SQLite`, then `SMS / handoff`.

**Voice-over:**
> "Twilio handles speech-to-text, text-to-speech and turn-taking. Our FastAPI service answers JSON
> frames: setup, prompt, interrupt, DTMF, and streams text tokens back. Four tools matter —
> availability, booking, SMS, escalation — and one agent loop works with OpenAI, Anthropic or Gemini.
> With no API key at all, a deterministic brain drives the same tools, which is how the test suite
> runs offline: forty-four tests, no network, two seconds."

### 2:15–2:40 — Proof: the free path and the tests

**On screen:** terminal — `pytest` → `47 passed`; then `python scripts/simulate_call.py` producing the
same booking conversation with `LLM_PROVIDER=simulator`.

**Voice-over:**
> "Clone it, run pytest, run the simulator: a judge can reproduce every claim in this video without a
> Twilio number, a phone, or an API key. Point a number at it and it becomes the line you just heard."

### 2:40–2:55 — What's next

**Voice-over over the dashboard:**
> "Next: token streaming straight from the model to cut first-token latency, warm transfer with a
> spoken handoff note, and a Korean-first voice for the Seoul restaurants we built this in."

### 2:55–3:00 — End card (3 seconds, no music sting)

**On screen:** `CallPilot` · GitHub URL · `python scripts/simulate_call.py`
**Voice-over:** "CallPilot. The phone gets answered."

---

## Shot list / props

1. Phone on a stand, screen visible, dialer → call → speaker on.
2. Laptop screen: dashboard at `/`, then `/api/calls/{sid}` JSON (pretty-printed in the browser).
3. Terminal: `pytest`, then `python scripts/simulate_call.py`.
4. Diagram (render the Mermaid from the README to PNG, dark background).
5. End card.

## Editing notes

- Keep the cold open's audio raw. Trim silence, not breaths — it is a real call.
- Never speed up the agent's speech in the edit; that is the thing being judged.
- Put the words "real phone call, recorded live" as a caption at 0:02.
- Blur the caller's phone number if it is a personal number; the agent already only shows the last
  four digits.
- Upload unlisted first, check captions, then set public before submitting the Devpost entry.

## YouTube description (paste)

```
CallPilot — a voice AI host for restaurant phone lines. Built for the Twilio Voice AI Hackathon,
Track 1 (The Voice AI Agent).

It answers a real Twilio number, checks live table availability, books, texts the confirmation,
handles barge-in and DTMF, and hands the call to a manager when asked. Twilio ConversationRelay
does the speech; a FastAPI agent streams tokens and calls tools (availability, booking, SMS,
escalation) through OpenAI / Anthropic / Gemini — or a deterministic offline brain when there is
no API key.

Run it without a phone or a key:
  git clone https://github.com/changjinj53-web/callpilot-voice-ai
  pip install -r requirements-dev.txt && pytest
  python scripts/simulate_call.py

0:00 live call · 0:15 barge-in · 0:30 booking · 1:00 SMS + summary · 1:15 escalation
1:45 architecture · 2:15 tests + offline demo · 2:40 what's next
```
