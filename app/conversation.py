"""Per-call conversation state shared by the relay and the agent brain."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .config import Settings
from .store import Store
from .tools import ToolContext, summarise_transcript


@dataclass
class ConversationState:
    call_sid: str
    caller_number: str
    ctx: ToolContext
    history: list[dict[str, Any]] = field(default_factory=list)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    last_caller_at: float = 0.0

    @classmethod
    def create(cls, *, call_sid: str, caller_number: str, store: Store, settings: Settings) -> "ConversationState":
        return cls(
            call_sid=call_sid,
            caller_number=caller_number,
            ctx=ToolContext(store=store, settings=settings, call_sid=call_sid, caller_number=caller_number),
        )

    # ------------------------------------------------------------- transcript
    def add_caller(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.transcript.append({"role": "caller", "text": text, "at": time.time()})
        self.history.append({"role": "user", "content": text})
        self.last_caller_at = time.time()

    def add_agent(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.transcript.append({"role": "agent", "text": text, "at": time.time()})
        self.history.append({"role": "assistant", "content": text})

    def note(self, kind: str, text: str) -> None:
        self.transcript.append({"role": "system", "kind": kind, "text": text, "at": time.time()})

    def caller_turns(self) -> list[str]:
        return [t["text"] for t in self.transcript if t.get("role") == "caller"]

    def summary(self) -> str:
        if self.ctx.end_summary:
            return self.ctx.end_summary
        return summarise_transcript(self.transcript, self.ctx)

    def outcome(self) -> str:
        if self.ctx.handoff_requested:
            return "escalated"
        if self.ctx.reservation_code:
            return "booked"
        if len(self.caller_turns()) > 1:
            return "info_only"
        return "no_action"
