"""Brain interface and factory."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, AsyncIterator, Callable, Protocol

if TYPE_CHECKING:  # pragma: no cover
    from ..config import Settings
    from ..conversation import ConversationState


class Brain(Protocol):
    """Turns a caller utterance into a streamed spoken reply."""

    name: str
    provider: str

    def respond(self, state: "ConversationState", utterance: str) -> AsyncIterator[str]:  # pragma: no cover
        ...


BrainFactory = Callable[["Settings"], Brain]


def chunk_text(text: str, size: int = 3) -> list[str]:
    """Split text into small word groups so the relay streams like a live model.

    Keeping the trailing space on each chunk matters: ConversationRelay joins
    tokens verbatim, so a missing space makes words run together.
    """
    parts = re.findall(r"\S+\s*|\s+", text or "")
    chunks: list[str] = []
    buffer: list[str] = []
    for part in parts:
        buffer.append(part)
        if len(buffer) >= size or part.endswith((".", "?", "!", ":", ";", ",")):
            chunks.append("".join(buffer))
            buffer = []
    if buffer:
        chunks.append("".join(buffer))
    return chunks


def build_brain(settings: "Settings") -> Brain:
    """Choose the brain from ``LLM_PROVIDER``; fall back to the simulator."""
    provider = (settings.llm_provider or "simulator").lower()

    if provider == "simulator" or (provider != "simulator" and not settings.llm_api_key):
        from .simulator import SimulatorBrain

        return SimulatorBrain(
            fallback_reason=(
                "" if provider == "simulator" else f"LLM_PROVIDER={provider} but LLM_API_KEY is empty"
            )
        )

    from .llm import LLMBrain
    from ..llm import make_provider

    return LLMBrain(provider=make_provider(settings), max_steps=settings.llm_max_tool_steps)
