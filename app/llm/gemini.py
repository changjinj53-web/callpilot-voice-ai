"""Google Gemini (generateContent) adapter with function calling."""

from __future__ import annotations

import json
from typing import Any

from .base import ChatProvider, ToolCall, Turn, parse_arguments


class GeminiProvider(ChatProvider):
    name = "gemini"

    def __init__(self, *, api_key: str, model: str, base_url: str = "https://generativelanguage.googleapis.com/v1beta", timeout: float = 20.0) -> None:
        super().__init__(
            api_key=api_key,
            model=model,
            base_url=base_url or "https://generativelanguage.googleapis.com/v1beta",
            timeout=timeout,
        )

    def _convert_contents(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        contents: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            if role == "user":
                contents.append({"role": "user", "parts": [{"text": str(message.get("content") or "")}]})
            elif role == "assistant":
                parts: list[dict[str, Any]] = []
                text = str(message.get("content") or "").strip()
                if text:
                    parts.append({"text": text})
                for call in message.get("tool_calls") or []:
                    parts.append({"functionCall": {"name": call["name"], "args": call["arguments"]}})
                if parts:
                    contents.append({"role": "model", "parts": parts})
            elif role == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": message.get("name", ""),
                                    "response": {"content": str(message.get("content", ""))},
                                }
                            }
                        ],
                    }
                )
        return contents

    def _payload(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": self._convert_contents(messages),
            "tools": [{"functionDeclarations": tools}],
            "generationConfig": {"temperature": 0.3, "maxOutputTokens": 400},
        }

    async def complete(self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        url = f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}"
        data = await self._post_json(
            url,
            headers={"Content-Type": "application/json"},
            payload=self._payload(system, messages, tools),
        )
        candidates = data.get("candidates") or []
        if not candidates:
            return Turn(text="")
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        texts: list[str] = []
        calls: list[ToolCall] = []
        for index, part in enumerate(parts):
            if "text" in part:
                texts.append(str(part["text"]))
            if "functionCall" in part:
                call = part["functionCall"] or {}
                calls.append(
                    ToolCall(
                        id=f"call_{index}",
                        name=str(call.get("name") or ""),
                        arguments=parse_arguments(call.get("args")),
                    )
                )
        return Turn(text="".join(texts).strip(), tool_calls=calls)
