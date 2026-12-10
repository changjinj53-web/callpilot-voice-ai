"""The LLM agent loop: tool calling, history, markdown stripping, graceful fallback."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from app.agent.llm import LLMBrain
from app.conversation import ConversationState
from app.llm.base import ChatProvider, ProviderError, ToolCall, Turn


class ScriptedProvider(ChatProvider):
    name = "scripted"
    model = "scripted-1"

    def __init__(self, turns: list[Turn]) -> None:
        super().__init__(api_key="test", model="scripted-1")
        self.turns = list(turns)
        self.requests: list[list[dict]] = []

    async def complete(self, *, system, messages, tools):  # noqa: ANN001
        self.requests.append([dict(m) for m in messages])
        if not self.turns:
            return Turn(text="Anything else?")
        return self.turns.pop(0)


class ExplodingProvider(ScriptedProvider):
    async def complete(self, *, system, messages, tools):  # noqa: ANN001
        raise ProviderError("upstream 503")


def state_for(store, settings, caller="+821030003084") -> ConversationState:
    return ConversationState.create(call_sid="CA-llm", caller_number=caller, store=store, settings=settings)


def collect(brain, state, line: str) -> str:
    async def run() -> str:
        return "".join([chunk async for chunk in brain.respond(state, line)])

    return asyncio.run(run())


def test_tool_call_then_answer(settings, store):
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    provider = ScriptedProvider(
        [
            Turn(tool_calls=[ToolCall(id="call_1", name="check_availability", arguments={"date": tomorrow, "party_size": 2})]),
            Turn(text="**We have 6 PM and 6:30 PM free.** Shall I book one?"),
        ]
    )
    brain = LLMBrain(provider=provider)
    state = state_for(store, settings)

    reply = collect(brain, state, "What times do you have tomorrow?")
    assert reply == "We have 6 PM and 6:30 PM free. Shall I book one?"
    assert len(provider.requests) == 2
    tool_messages = [m for m in provider.requests[1] if m.get("role") == "tool"]
    assert tool_messages and tool_messages[0]["tool_call_id"] == "call_1"
    assert '"ok": true' in tool_messages[0]["content"]
    assert state.history[-1]["role"] == "assistant"


def test_booking_through_the_model(settings, store):
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    provider = ScriptedProvider(
        [
            Turn(
                tool_calls=[
                    ToolCall(
                        id="call_book",
                        name="book_reservation",
                        arguments={
                            "name": "Changjin Jung",
                            "phone": "+821030003084",
                            "date": tomorrow,
                            "time": "19:00",
                            "party_size": 2,
                        },
                    )
                ]
            ),
            Turn(text="Booked. Your code is C P dash 4 2 X Q."),
        ]
    )
    brain = LLMBrain(provider=provider)
    state = state_for(store, settings)
    reply = collect(brain, state, "Book two for tomorrow at seven under Changjin Jung please")
    assert "Booked" in reply
    assert len(store.reservations_on(tomorrow)) == 1
    assert state.ctx.reservation_code.startswith("CP-")
    assert store.outbox(), "confirmation text recorded"


def test_markdown_is_stripped_for_speech(settings, store):
    provider = ScriptedProvider([Turn(text="- **Yes**, we do.\n- Second line")])
    brain = LLMBrain(provider=provider)
    reply = collect(brain, state_for(store, settings), "Do you have high chairs?")
    assert "**" not in reply and "*" not in reply
    assert "\n" not in reply


def test_provider_failure_falls_back_to_simulator(settings, store):
    provider = ExplodingProvider([])
    brain = LLMBrain(provider=provider)
    state = state_for(store, settings)
    reply = collect(brain, state, "Where are you located?")
    assert "Dosan-daero" in reply or "Apgujeong" in reply
    assert state.history[-1]["role"] == "assistant"
    assert sum(1 for t in state.transcript if t["role"] == "caller") == 1


def test_tool_step_limit_is_bounded(settings, store):
    loop_turn = Turn(tool_calls=[ToolCall(id="call_x", name="lookup_faq", arguments={"topic": "hours"})])
    provider = ScriptedProvider([loop_turn] * 20)
    brain = LLMBrain(provider=provider, max_steps=3)
    reply = collect(brain, state_for(store, settings), "Tell me the hours")
    assert reply  # never silent, even if the model loops
    assert len(provider.requests) == 3
