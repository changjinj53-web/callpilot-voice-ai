"""OpenAI ``/chat/completions`` adapter.

Works unchanged for OpenAI, Azure OpenAI (with your deployment base URL), Groq,
Together, OpenRouter, vLLM, LM Studio and Ollama's ``/v1`` endpoint.
"""

from __future__ import annotations

import json
from typing import Any

from .base import ChatProvider, ToolCall, Turn, parse_arguments


class OpenAICompatProvider(ChatProvider):
    name = "openai"

    def _convert_messages(self, system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for message in messages:
            role = message.get("role")
            if role == "user":
                converted.append({"role": "user", "content": message.get("content", "")})
            elif role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": message.get("content") or None}
                tool_calls = message.get("tool_calls") or []
                if tool_calls:
                    entry["tool_calls"] = [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {"name": call["name"], "arguments": json.dumps(call["arguments"])},
                        }
                        for call in tool_calls
                    ]
                converted.append(entry)
            elif role == "tool":
                converted.append(
                    {
                        "role": "tool",
                        "tool_call_id": message.get("tool_call_id", ""),
                        "content": str(message.get("content", "")),
                    }
                )
        return converted

    def _payload(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "model": self.model,
            "messages": self._convert_messages(system, messages),
            "tools": [{"type": "function", "function": schema} for schema in tools],
            "tool_choice": "auto",
            "temperature": 0.3,
            "max_tokens": 400,
        }

    async def complete(self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        payload = self._payload(system, messages, tools)
        data = await self._post_json(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            payload=payload,
        )
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        calls = [
            ToolCall(
                id=call.get("id") or f"call_{index}",
                name=(call.get("function") or {}).get("name", ""),
                arguments=parse_arguments((call.get("function") or {}).get("arguments")),
            )
            for index, call in enumerate(message.get("tool_calls") or [])
        ]
        return Turn(text=str(message.get("content") or ""), tool_calls=calls)
