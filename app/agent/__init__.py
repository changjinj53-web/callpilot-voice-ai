"""Agent brains.

A brain takes a caller utterance and yields spoken reply chunks. Two
implementations ship:

* :class:`SimulatorBrain` — deterministic, rule based, needs no API key. It calls
  the same tools as production, which is what makes the demo and the test suite
  runnable offline.
* :class:`LLMBrain` — a tool-calling loop over OpenAI-compatible, Anthropic or
  Gemini chat APIs.
"""

from __future__ import annotations

from .base import Brain, BrainFactory, build_brain, chunk_text
from .llm import LLMBrain
from .simulator import SimulatorBrain

__all__ = ["Brain", "BrainFactory", "build_brain", "chunk_text", "LLMBrain", "SimulatorBrain"]
