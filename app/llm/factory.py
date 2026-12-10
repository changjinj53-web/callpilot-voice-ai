"""Pick the provider from settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .anthropic import AnthropicProvider
from .base import ChatProvider, ProviderError
from .gemini import GeminiProvider
from .openai_compat import OpenAICompatProvider

if TYPE_CHECKING:  # pragma: no cover
    from ..config import Settings


def make_provider(settings: "Settings") -> ChatProvider:
    provider = (settings.llm_provider or "openai").lower()
    common = {
        "api_key": settings.llm_api_key,
        "model": settings.llm_model,
        "timeout": settings.llm_timeout,
    }
    if provider == "openai":
        return OpenAICompatProvider(base_url=settings.llm_base_url, **common)
    if provider == "anthropic":
        base = settings.llm_base_url
        if "anthropic.com" not in base:
            base = "https://api.anthropic.com"
        return AnthropicProvider(base_url=base, **common)
    if provider == "gemini":
        base = settings.llm_base_url
        if "googleapis.com" not in base:
            base = "https://generativelanguage.googleapis.com/v1beta"
        return GeminiProvider(base_url=base, **common)
    raise ProviderError(f"Unknown LLM_PROVIDER '{provider}'. Use simulator, openai, anthropic or gemini.")
