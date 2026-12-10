"""LLM provider adapters.

One small interface (:class:`ChatProvider`) normalises OpenAI-compatible,
Anthropic and Gemini chat APIs into the same ``Turn`` so the agent loop does not
care which model is behind it.
"""

from __future__ import annotations

from .base import ChatProvider, ProviderError, ToolCall, Turn
from .factory import make_provider

__all__ = ["ChatProvider", "ProviderError", "ToolCall", "Turn", "make_provider"]
