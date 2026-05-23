from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.payload import (
    AnthropicCompressRequest,
    AnthropicMessage,
    OpenAICompressRequest,
    OpenAIMessage,
)


def test_anthropic_message_string_content():
    msg = AnthropicMessage(role="user", content="hello")
    assert msg.role == "user"
    assert msg.content == "hello"


def test_anthropic_message_list_content():
    block = {"type": "tool_result", "content": "output"}
    msg = AnthropicMessage(role="user", content=[block])
    assert isinstance(msg.content, list)


def test_anthropic_compress_request_valid():
    req = AnthropicCompressRequest(
        model="claude-sonnet-4-20250514",
        max_tokens=100,
        messages=[{"role": "user", "content": "hi"}],
    )
    assert req.model == "claude-sonnet-4-20250514"
    assert req.max_tokens == 100
    assert req.system is None


def test_anthropic_compress_request_with_system_string():
    req = AnthropicCompressRequest(
        model="claude-sonnet-4-20250514",
        max_tokens=100,
        messages=[{"role": "user", "content": "hi"}],
        system="You are a helpful assistant.",
    )
    assert req.system == "You are a helpful assistant."


def test_anthropic_compress_request_with_system_list():
    req = AnthropicCompressRequest(
        model="claude-sonnet-4-20250514",
        max_tokens=100,
        messages=[{"role": "user", "content": "hi"}],
        system=[{"type": "text", "text": "You are helpful."}],
    )
    assert isinstance(req.system, list)


def test_anthropic_compress_request_extra_fields_preserved():
    req = AnthropicCompressRequest(
        model="claude-sonnet-4-20250514",
        max_tokens=100,
        messages=[{"role": "user", "content": "hi"}],
        tools=[{"name": "search", "description": "web search"}],
        temperature=0.7,
    )
    dumped = req.model_dump()
    assert "tools" in dumped
    assert dumped["temperature"] == 0.7


def test_anthropic_compress_request_missing_required():
    with pytest.raises(ValidationError):
        AnthropicCompressRequest(
            messages=[{"role": "user", "content": "hi"}],
        )


def test_openai_message_valid():
    msg = OpenAIMessage(role="user", content="hello")
    assert msg.role == "user"


def test_openai_message_none_content():
    msg = OpenAIMessage(role="assistant", content=None)
    assert msg.content is None


def test_openai_compress_request_valid():
    req = OpenAICompressRequest(
        model="gpt-4o",
        messages=[{"role": "user", "content": "hi"}],
    )
    assert req.stream is False


def test_openai_compress_request_stream_true():
    req = OpenAICompressRequest(
        model="gpt-4o",
        messages=[{"role": "user", "content": "hi"}],
        stream=True,
    )
    assert req.stream is True


def test_openai_compress_request_extra_fields_preserved():
    req = OpenAICompressRequest(
        model="gpt-4o",
        messages=[{"role": "user", "content": "hi"}],
        temperature=0.5,
        max_tokens=200,
    )
    dumped = req.model_dump()
    assert dumped["temperature"] == 0.5
    assert dumped["max_tokens"] == 200
