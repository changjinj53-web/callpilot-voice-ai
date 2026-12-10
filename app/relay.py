"""Twilio ConversationRelay WebSocket protocol.

Twilio sends JSON frames on the socket and expects JSON text tokens back:

    inbound : {"type": "setup", "callSid": ..., "from": ..., "to": ...}
              {"type": "prompt", "voicePrompt": "...", "last": true}
              {"type": "interrupt", "utteranceUntilInterrupt": "..."}
              {"type": "dtmf", "digit": "1"}
              {"type": "error", "description": "..."}
    outbound: {"type": "text", "token": "...", "last": false, "interruptible": true}
              {"type": "end", "handoff": false}

The interesting parts are (a) never blocking the read loop, so barge-in frames
arrive while the agent is talking, and (b) cancelling the in-flight generation
when the caller interrupts, so stale tokens are not spoken.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect

from .agent.base import Brain
from .config import Settings
from .conversation import ConversationState
from .store import Store

log = logging.getLogger(__name__)


class RelaySession:
    """One phone call."""

    def __init__(self, websocket: WebSocket, *, brain: Brain, store: Store, settings: Settings) -> None:
        self.ws = websocket
        self.brain = brain
        self.store = store
        self.settings = settings
        self.state: ConversationState | None = None
        self._gen: asyncio.Task[None] | None = None
        self._gen_id = 0
        self._pending_prompt: list[str] = []
        self._closed = False
        self._finished = False
        self._interrupts = 0
        self._tokens = 0
        self._latencies: list[float] = []

    # ------------------------------------------------------------------ entry
    async def run(self) -> None:
        await self.ws.accept()
        try:
            while not self._closed:
                try:
                    raw = await self.ws.receive_text()
                except WebSocketDisconnect:
                    break
                except RuntimeError:  # socket already closed by the other side
                    break
                try:
                    message = json.loads(raw)
                except (TypeError, ValueError):
                    log.debug("ignoring non-JSON frame: %r", raw[:120])
                    continue
                try:
                    await self.handle(message)
                except Exception:  # one bad frame must not kill the call
                    log.exception("error handling relay frame %s", message.get("type"))
        finally:
            await self.close()

    async def close(self) -> None:
        self._cancel_generation()
        await self._finish(reason="socket_closed")

    # ----------------------------------------------------------------- frames
    async def handle(self, message: dict[str, Any]) -> None:
        kind = str(message.get("type") or "")

        if kind == "setup":
            await self._on_setup(message)
        elif kind == "prompt":
            await self._on_prompt(message)
        elif kind == "interrupt":
            self._on_interrupt(message)
        elif kind == "dtmf":
            await self._on_dtmf(message)
        elif kind == "error":
            log.warning("ConversationRelay error: %s", message.get("description"))
            if self.state:
                self.store.add_event(self.state.call_sid, "relay_error", str(message.get("description"))[:500])
        else:
            log.debug("unhandled relay frame type=%s", kind)

    async def _on_setup(self, message: dict[str, Any]) -> None:
        call_sid = str(message.get("callSid") or f"local-{int(time.time() * 1000)}")
        caller = str(message.get("from") or "")
        to = str(message.get("to") or "")
        self.state = ConversationState.create(
            call_sid=call_sid,
            caller_number=caller,
            store=self.store,
            settings=self.settings,
        )
        self.store.start_call(call_sid, caller, to)
        self.store.add_event(call_sid, "call_started", f"from={caller} to={to}")
        log.info(
            "call started sid=%s from=%s brain=%s",
            call_sid,
            caller or "unknown",
            getattr(self.brain, "provider_label", getattr(self.brain, "name", "?")),
        )

    async def _on_prompt(self, message: dict[str, Any]) -> None:
        if self.state is None:
            return
        text = str(message.get("voicePrompt") or "").strip()
        last = bool(message.get("last", True))

        if not last:
            # Interim speech result: hold it until Twilio marks the utterance final.
            self._pending_prompt.append(text)
            return

        if self._pending_prompt:
            self._pending_prompt.append(text)
            text = " ".join(part for part in self._pending_prompt if part).strip()
            self._pending_prompt.clear()

        if not text:
            return
        if self.state.ctx.ended:
            return

        self.store.append_turn(self.state.call_sid, "caller", text)
        await self._start_generation(text)

    def _on_interrupt(self, message: dict[str, Any]) -> None:
        if self.state is None:
            return
        heard = str(message.get("utteranceUntilInterrupt") or "").strip()
        self._interrupts += 1
        self._cancel_generation()
        self.state.note("interrupted", heard)
        self.store.add_event(self.state.call_sid, "barge_in", heard[:300])
        log.info("barge-in sid=%s heard=%r", self.state.call_sid, heard[:120])

    async def _on_dtmf(self, message: dict[str, Any]) -> None:
        digit = str(message.get("digit") or "").strip()
        if self.state is None or not digit:
            return
        self.store.add_event(self.state.call_sid, "dtmf", digit)
        if digit == "0":
            self._cancel_generation()
            await self._start_generation("I'd like to speak to a person, please.")
        elif digit == "1":
            self._cancel_generation()
            await self._start_generation("Yes, that's right.")
        else:
            self._cancel_generation()
            await self._start_generation(f"(The caller pressed {digit} on the keypad.)")

    # ------------------------------------------------------------- generation
    async def _start_generation(self, utterance: str) -> None:
        self._cancel_generation()
        self._gen_id += 1
        gen_id = self._gen_id
        self._gen = asyncio.create_task(self._generate(gen_id, utterance))

    def _cancel_generation(self) -> None:
        self._gen_id += 1  # invalidates tokens from any task still winding down
        if self._gen is not None and not self._gen.done():
            self._gen.cancel()
        self._gen = None

    async def _generate(self, gen_id: int, utterance: str) -> None:
        assert self.state is not None
        state = self.state
        started = time.perf_counter()
        first_token_ms: float | None = None
        spoken: list[str] = []

        try:
            async for chunk in self.brain.respond(state, utterance):
                if gen_id != self._gen_id or self._closed:
                    return
                if not chunk:
                    continue
                if first_token_ms is None:
                    first_token_ms = (time.perf_counter() - started) * 1000.0
                spoken.append(chunk)
                self._tokens += 1
                await self._send_text(chunk, last=False)
                if self.settings.token_delay_ms > 0:
                    await asyncio.sleep(self.settings.token_delay_ms / 1000.0)
            if gen_id != self._gen_id or self._closed:
                return
            await self._send_text("", last=True)

            reply = "".join(spoken).strip()
            if reply:
                self.store.append_turn(state.call_sid, "agent", reply)
            latency = (time.perf_counter() - started) * 1000.0
            self._latencies.append(first_token_ms if first_token_ms is not None else latency)
            log.info(
                "turn sid=%s first_token_ms=%.0f total_ms=%.0f chars=%d",
                state.call_sid,
                first_token_ms or 0.0,
                latency,
                len(reply),
            )

            if state.ctx.ended or state.ctx.handoff_requested:
                await self._finish(reason="agent_ended")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # don't leave the caller in silence
            log.exception("generation failed")
            if gen_id == self._gen_id:
                self.store.add_event(state.call_sid, "generation_error", repr(exc)[:500])
                await self._send_text("Sorry, I'm having a little trouble. Could you say that again?", last=True)

    async def _send_text(self, token: str, *, last: bool) -> None:
        await self._send({"type": "text", "token": token, "last": last, "interruptible": True})

    async def _send(self, payload: dict[str, Any]) -> None:
        if self._closed:
            return
        try:
            await self.ws.send_text(json.dumps(payload))
        except (WebSocketDisconnect, RuntimeError):
            self._closed = True

    # ------------------------------------------------------------------ close
    async def _finish(self, *, reason: str) -> None:
        if self.state is None or self._finished:
            return
        self._finished = True
        state = self.state
        handoff = state.ctx.handoff_requested
        summary = state.summary()
        outcome = state.outcome()
        self.store.finish_call(
            state.call_sid,
            outcome=outcome,
            summary=summary,
            reservation_code=state.ctx.reservation_code,
        )
        self.store.add_event(
            state.call_sid,
            "call_ended",
            f"reason={reason} outcome={outcome} turns={len(state.caller_turns())} barge_ins={self._interrupts}",
        )
        if reason != "socket_closed":
            await self._send({"type": "end", "handoff": handoff})
            self._closed = True
        log.info("call ended sid=%s outcome=%s turns=%d", state.call_sid, outcome, len(state.caller_turns()))
