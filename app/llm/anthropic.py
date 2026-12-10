"""Anthropic Messages API adapter (tool use blocks)."""

from __future__ import annotations

import json
from typing import Any

from .base import ChatProvider, ToolCall, Turn, parse_arguments


class AnthropicProvider(ChatProvider):
    name = "anthropic"

    def __init__(self, *, api_key: str, model: str, base_url: str = "https://api.anthropic.com", timeout: float = 20.0) -> None:
        super().__init__(api_key=api_key, model=model, base_url=base_url or "https://api.anthropic.com", timeout=timeout)

    def _convert_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            if role == "user":
                text = str(message.get("content") or "")
                if converted and converted[-1]["role"] == "user" and isinstance(converted[-1]["content"], str):
                    converted[-1]["content"] = f"{converted[-1]['content']}\n{text}".strip()
                else:
                    converted.append({"role": "user", "content": text})
            elif role == "assistant":
                blocks: list[dict[str, Any]] = []
                text = str(message.get("content") or "").strip()
                if text:
                    blocks.append({"type": "text", "text": text})
                for call in message.get("tool_calls") or []:
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": call["id"],
                            "name": call["name"],
                            "input": call["arguments"],
                        }
                    )
                converted.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "(no reply)"}]})
            elif role == "tool":
                block = {
                    "type": "tool_result",
                    "tool_use_id": message.get("tool_call_id", ""),
                    "content": str(message.get("content", "")),
                }
                if converted and converted[-1]["role"] == "user" and isinstance(converted[-1]["content"], list):
                    converted[-1]["content"].append(block)
                else:
                    converted.append({"role": "user", "content": [block]})
        return converted

    def _payload(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "model": self.model,
            "max_tokens": 400,
            "temperature": 0.3,
            "system": system,
            "messages": self._convert_messages(messages),
            "tools": [
                {"name": schema["name"], "description": schema.get("description", ""), "input_schema": schema["parameters"]}
                for schema in tools
            ],
        }

    async def complete(self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        data = await self._post_json(
            f"{self.base_url}/v1/messages",
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            payload=self._payload(system, messages, tools),
        )
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        for block in data.get("content") or []:
            if block.get("type") == "text":
                text_parts.append(str(block.get("text") or ""))
            elif block.get("type") == "tool_use":
                calls.append(
                    ToolCall(
                        id=block.get("id") or "call_0",
                        name=str(block.get("name") or ""),
                        arguments=parse_arguments(block.get("input")),
                    )
                )
        return Turn(text="".join(text_parts).strip(), tool_calls=calls)
