"""WebSocket protocol tests with a real ASGI app and a scripted socket."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import create_app
from app.relay import RelaySession


def _read_turn(ws, limit: int = 500) -> str:
    """Read frames until the agent marks the end of its utterance."""
    chunks: list[str] = []
    for _ in range(limit):
        message = ws.receive_json()
        if message.get("type") == "text":
            if message.get("last"):
                return "".join(chunks).strip()
            chunks.append(message.get("token", ""))
        elif message.get("type") == "end":
            return "".join(chunks).strip()
    raise AssertionError("no end-of-turn frame")


@pytest.fixture()
def client(settings, store, brain):
    app = create_app(settings=settings, store=store, brain=brain)
    with TestClient(app) as test_client:
        yield test_client


def test_websocket_books_a_table(client, store):
    from datetime import datetime, timedelta

    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "setup", "callSid": "CA-ws-1", "from": "+821030003084", "to": "+8225550100"})
        ws.send_json({"type": "prompt", "voicePrompt": "Hi, a table for two tomorrow at six pm please", "last": True})
        offer = _read_turn(ws)
        assert "Shall I book" in offer

        ws.send_json({"type": "prompt", "voicePrompt": "Yes please", "last": True})
        assert "name" in _read_turn(ws).lower()

        ws.send_json({"type": "prompt", "voicePrompt": "Changjin Jung", "last": True})
        assert "ending 3084" in _read_turn(ws)

        ws.send_json({"type": "prompt", "voicePrompt": "Yes, that's right", "last": True})
        confirmation = _read_turn(ws)
        assert "all set" in confirmation

    reservations = store.reservations_on(tomorrow)
    assert len(reservations) == 1
    record = store.get_call("CA-ws-1")
    assert record is not None
    assert record["outcome"] == "booked"
    assert any(turn["role"] == "agent" for turn in record["transcript"])


def test_websocket_rejects_empty_prompt(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "setup", "callSid": "CA-ws-2", "from": "+821000000000"})
        ws.send_json({"type": "prompt", "voicePrompt": "   ", "last": True})
        ws.send_json({"type": "prompt", "voicePrompt": "Hello", "last": True})
        reply = _read_turn(ws)
        assert reply


# --------------------------------------------------------------------------- unit
class ScriptedSocket:
    """Feeds JSON frames, with numeric entries acting as 'wait this long'."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.sent: list[dict[str, Any]] = []
        self.closed = False

    async def accept(self) -> None:
        return None

    async def receive_text(self) -> str:
        while self.script:
            item = self.script.pop(0)
            if isinstance(item, (int, float)):
                await asyncio.sleep(float(item))
                continue
            return json.dumps(item)
        raise WebSocketDisconnect(1000)

    async def send_text(self, payload: str) -> None:
        if self.closed:
            raise RuntimeError("socket closed")
        self.sent.append(json.loads(payload))


class SlowBrain:
    name = "slow"
    provider = "slow"

    async def respond(self, state, utterance):  # noqa: ANN001
        for index in range(80):
            await asyncio.sleep(0.005)
            yield f"word{index} "


def _payloads(sent: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [frame for frame in sent if frame.get("type") == kind]


def test_barge_in_cancels_in_flight_tokens(settings, store):
    socket = ScriptedSocket(
        [
            {"type": "setup", "callSid": "CA-interrupt", "from": "+821030003084"},
            {"type": "prompt", "voicePrompt": "Tell me everything", "last": True},
            0.05,
            {"type": "interrupt", "utteranceUntilInterrupt": "Actually, stop"},
            0.01,
        ]
    )
    session = RelaySession(socket, brain=SlowBrain(), store=store, settings=settings)
    asyncio.run(session.run())

    tokens = _payloads(socket.sent, "text")
    assert tokens, "the agent started speaking"
    assert not any(frame.get("last") for frame in tokens), "interrupted turn must not be closed as a full reply"
    assert len(tokens) < 80, "generation stopped early"
    kinds = [event["kind"] for event in store.events("CA-interrupt")]
    assert "barge_in" in kinds
    assert "call_ended" in kinds


def test_dtmf_zero_escalates_and_ends_call(settings, store):
    socket = ScriptedSocket(
        [
            {"type": "setup", "callSid": "CA-dtmf", "from": "+821030003084"},
            {"type": "dtmf", "digit": "0"},
            0.4,
        ]
    )
    session = RelaySession(socket, brain=__import__("app.agent.simulator", fromlist=["SimulatorBrain"]).SimulatorBrain(), store=store, settings=settings)
    asyncio.run(session.run())

    assert any("manager" in frame.get("token", "").lower() for frame in _payloads(socket.sent, "text"))
    ends = _payloads(socket.sent, "end")
    assert ends and ends[0]["handoff"] is True
    record = store.get_call("CA-dtmf")
    assert record["outcome"] == "escalated"


def test_interim_prompts_are_buffered(settings, store, brain):
    socket = ScriptedSocket(
        [
            {"type": "setup", "callSid": "CA-interim", "from": "+821030003084"},
            {"type": "prompt", "voicePrompt": "I would like to book", "last": False},
            {"type": "prompt", "voicePrompt": "a table for four", "last": True},
            0.2,
        ]
    )
    session = RelaySession(socket, brain=brain, store=store, settings=settings)
    asyncio.run(session.run())
    record = store.get_call("CA-interim")
    assert record["transcript"][0]["text"] == "I would like to book a table for four"
