"""Request translation for each provider — no network."""

from __future__ import annotations

import asyncio

from app.llm.anthropic import AnthropicProvider
from app.llm.base import ToolCall
from app.llm.gemini import GeminiProvider
from app.llm.openai_compat import OpenAICompatProvider

TOOLS = [{"name": "check_availability", "description": "check", "parameters": {"type": "object", "properties": {}}}]
MESSAGES = [
    {"role": "user", "content": "Table for two tomorrow?"},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "check_availability", "arguments": {"party_size": 2}}]},
    {"role": "tool", "tool_call_id": "c1", "name": "check_availability", "content": '{"ok": true}'},
]


def test_openai_payload_and_parsing():
    provider = OpenAICompatProvider(api_key="k", model="gpt-4o-mini", base_url="https://api.openai.com/v1")
    payload = provider._payload("system", MESSAGES, TOOLS)
    assert payload["model"] == "gpt-4o-mini"
    assert payload["tools"][0]["function"]["name"] == "check_availability"
    assert payload["messages"][0] == {"role": "system", "content": "system"}
    assert payload["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"party_size": 2}'
    assert payload["messages"][3]["role"] == "tool"

    async def fake_post(url, *, headers, payload):  # noqa: ANN001
        assert url.endswith("/chat/completions")
        return {
            "choices": [
                {
                    "message": {
                        "content": "We have six.",
                        "tool_calls": [{"id": "c2", "function": {"name": "check_availability", "arguments": '{"date": "2026-12-11", "party_size": 2}'}}],
                    }
                }
            ]
        }

    provider._post_json = fake_post  # type: ignore[assignment]
    turn = asyncio.run(provider.complete(system="s", messages=MESSAGES, tools=TOOLS))
    assert turn.text == "We have six."
    assert turn.tool_calls[0].arguments["party_size"] == 2


def test_anthropic_merges_tool_results_and_parses_blocks():
    provider = AnthropicProvider(api_key="k", model="claude-sonnet-4-5")
    messages = MESSAGES + [{"role": "tool", "tool_call_id": "c9", "name": "lookup_faq", "content": "{}"}]
    converted = provider._convert_messages(messages)
    # consecutive tool results collapse into one user turn with two blocks
    assert converted[2]["role"] == "user"
    assert len(converted[2]["content"]) == 2
    assert converted[2]["content"][0]["type"] == "tool_result"
    assert converted[1]["content"][0]["type"] == "tool_use"

    async def fake_post(url, *, headers, payload):  # noqa: ANN001
        assert "anthropic" in url
        assert headers["x-api-key"] == "k"
        return {"content": [{"type": "text", "text": "Yes, six o'clock."}, {"type": "tool_use", "id": "t1", "name": "book_reservation", "input": {"party_size": 2}}]}

    provider._post_json = fake_post  # type: ignore[assignment]
    turn = asyncio.run(provider.complete(system="s", messages=messages, tools=TOOLS))
    assert turn.text == "Yes, six o'clock."
    assert isinstance(turn.tool_calls[0], ToolCall)
    assert turn.tool_calls[0].name == "book_reservation"


def test_gemini_payload_and_parsing():
    provider = GeminiProvider(api_key="k", model="gemini-2.5-flash")
    payload = provider._payload("system", MESSAGES, TOOLS)
    assert payload["systemInstruction"]["parts"][0]["text"] == "system"
    assert payload["tools"][0]["functionDeclarations"][0]["name"] == "check_availability"
    roles = [content["role"] for content in payload["contents"]]
    assert roles == ["user", "model", "user"]

    async def fake_post(url, *, headers, payload):  # noqa: ANN001
        assert "generateContent" in url and "key=k" in url
        return {"candidates": [{"content": {"parts": [{"text": "Six works."}, {"functionCall": {"name": "check_availability", "args": {"party_size": 2}}}]}}]}

    provider._post_json = fake_post  # type: ignore[assignment]
    turn = asyncio.run(provider.complete(system="s", messages=MESSAGES, tools=TOOLS))
    assert turn.text == "Six works."
    assert turn.tool_calls[0].name == "check_availability"
