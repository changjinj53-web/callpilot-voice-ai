"""Tool-calling agent loop over any :class:`~app.llm.base.ChatProvider`."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import TYPE_CHECKING, AsyncIterator
from zoneinfo import ZoneInfo

from ..tools import clock_label, run_tool, tool_schemas
from .base import chunk_text
from .prompts import system_prompt
from .simulator import SimulatorBrain

if TYPE_CHECKING:  # pragma: no cover
    from ..conversation import ConversationState
    from ..llm.base import ChatProvider

log = logging.getLogger(__name__)


class LLMBrain:
    """Runs the model, executes the tools it asks for, streams the final answer."""

    name = "llm"

    def __init__(self, *, provider: "ChatProvider", max_steps: int = 5) -> None:
        self.provider = provider
        self.max_steps = max_steps
        self.provider_name = provider.name
        self._fallback = SimulatorBrain()

    @property
    def provider_label(self) -> str:
        return f"{self.provider.name}:{self.provider.model}"

    def _system(self, state: "ConversationState") -> str:
        settings = state.ctx.settings
        now = datetime.now(ZoneInfo(settings.timezone))
        last_seating_minutes = settings.close_hour * 60 - settings.slot_minutes
        return system_prompt(
            settings,
            caller_number=state.caller_number,
            now=clock_label(now),
            today=now.strftime("%Y-%m-%d"),
            weekday=now.strftime("%A"),
            last_seating=f"{last_seating_minutes // 60}:{last_seating_minutes % 60:02d}",
        )

    async def respond(self, state: "ConversationState", utterance: str) -> AsyncIterator[str]:
        utterance = (utterance or "").strip()
        if utterance:
            state.add_caller(utterance)

        try:
            reply = await self._run(state)
        except Exception as exc:  # degrade to the deterministic brain, never dead air
            log.warning("LLM brain failed (%s); falling back to simulator", exc)
            state.note("fallback", f"LLM error: {exc!r}")
            reply = await self._fallback_reply(state, utterance)

        if reply:
            state.add_agent(reply)
        for chunk in chunk_text(reply or ""):
            yield chunk

    async def _fallback_reply(self, state: "ConversationState", utterance: str) -> str:
        # Call the dialogue manager directly: the caller turn is already in both history
        # and transcript, and this method's caller does the add_agent for the reply.
        return (await self._fallback._reply(state, utterance)).strip()

    async def _run(self, state: "ConversationState") -> str:
        messages: list[dict] = list(state.history)
        tools = tool_schemas()

        for step in range(self.max_steps):
            turn = await self.provider.complete(system=self._system(state), messages=messages, tools=tools)

            if turn.tool_calls:
                assistant_message = {
                    "role": "assistant",
                    "content": turn.text,
                    "tool_calls": [
                        {"id": call.id, "name": call.name, "arguments": call.arguments} for call in turn.tool_calls
                    ],
                }
                messages.append(assistant_message)
                state.history.append(assistant_message)

                for call in turn.tool_calls:
                    result = await run_tool(call.name, call.arguments, state.ctx)
                    tool_message = {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                    messages.append(tool_message)
                    state.history.append(tool_message)
                continue

            text = (turn.text or "").strip()
            if text:
                return _strip_markdown(text)
            break

        return "Sorry, could you say that once more? I want to make sure I get it right."


def _strip_markdown(text: str) -> str:
    """Keep model output speakable: drop bullets, emphasis and link syntax."""
    cleaned = text.replace("**", "").replace("__", "").replace("`", "")
    cleaned = re.sub(r"^\s*(?:[-*•]|\d+\.)\s+", "", cleaned, flags=re.M)
    cleaned = re.sub(r"\[(.+?)\]\((.+?)\)", r"\1", cleaned)
    cleaned = re.sub(r"\n+", " ", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()
