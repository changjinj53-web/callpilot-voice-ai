#!/usr/bin/env python3
"""Talk to CallPilot from a terminal: no Twilio number, no phone, no API key.

    python scripts/simulate_call.py                 # scripted demo conversation
    python scripts/simulate_call.py --interactive   # type your own lines
    python scripts/simulate_call.py --reset --db demo.db

The script drives the exact same brain and tools the phone line uses, so what
you see here is what a caller hears.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent import build_brain  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.conversation import ConversationState  # noqa: E402
from app.store import Store  # noqa: E402

DEMO_LINES = [
    "Hi, I'd like to book a table for two tomorrow at six pm.",
    "Yes, that sounds good.",
    "It's Changjin Jung.",
    "Yes, use this number.",
    "What's the parking situation?",
    "Perfect, thanks. Bye!",
]


async def run_dialogue(*, brain, state, lines, interactive: bool, out=print) -> None:
    settings = state.ctx.settings
    out(f"[CallPilot] Thanks for calling {settings.business_name}. This is Aria, the virtual host. How can I help?")
    queue = list(lines)
    while True:
        if interactive:
            try:
                line = input("Caller  > ").strip()
            except (EOFError, KeyboardInterrupt):
                out("")
                break
            if not line:
                continue
            if line.lower() in {"quit", "exit"}:
                break
        else:
            if not queue:
                break
            line = queue.pop(0)
            out(f"Caller  > {line}")

        chunks: list[str] = []
        async for chunk in brain.respond(state, line):
            chunks.append(chunk)
        out(f"CallPilot > {''.join(chunks).strip()}")

        if state.ctx.ended or state.ctx.handoff_requested:
            break


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulate a CallPilot phone call locally.")
    parser.add_argument("--interactive", "-i", action="store_true", help="type your own caller lines")
    parser.add_argument("--db", default="callpilot-sim.db", help="SQLite file for simulated calls")
    parser.add_argument("--reset", action="store_true", help="delete the database first")
    parser.add_argument("--caller", default="+821030003084", help="caller ID to simulate")
    parser.add_argument("--setup-demo", action="store_true", help="pretend it is tomorrow 6pm (adds a welcome line)")
    args = parser.parse_args()

    if args.reset and os.path.exists(args.db):
        os.remove(args.db)

    settings = replace(get_settings(), database_path=args.db, token_delay_ms=0)
    store = Store(settings.database_path)
    brain = build_brain(settings)
    state = ConversationState.create(call_sid=f"sim-{datetime.now():%Y%m%d-%H%M%S}", caller_number=args.caller, store=store, settings=settings)
    store.start_call(state.call_sid, args.caller, "+8225550100")

    print(f"Brain: {getattr(brain, 'provider_label', getattr(brain, 'name', '?'))}")
    print(f"Today: {state.ctx.today} · tomorrow: {(datetime.now() + timedelta(days=1)):%Y-%m-%d}")
    print("-" * 72)

    asyncio.run(run_dialogue(brain=brain, state=state, lines=DEMO_LINES, interactive=args.interactive))

    store.finish_call(
        state.call_sid,
        outcome=state.outcome(),
        summary=state.summary(),
        reservation_code=state.ctx.reservation_code,
    )
    print("-" * 72)
    print(f"Outcome: {state.outcome()}")
    print(f"Summary: {state.summary()}")
    print(f"Stored in {args.db}")
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
