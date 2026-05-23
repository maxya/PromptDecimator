from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class AnthropicMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: str
    content: str | list[dict[str, Any]]


class AnthropicCompressRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str
    messages: list[AnthropicMessage]
    max_tokens: int
    # system may be a plain string or a list of content blocks per the Anthropic API spec
    system: str | list[dict[str, Any]] | None = None


class OpenAIMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: str
    content: str | list[dict[str, Any]] | None = None


class OpenAICompressRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str
    messages: list[OpenAIMessage]
    stream: bool = False


class CompressResponse(BaseModel):
    messages: list[dict[str, Any]]
    original_bytes: int
    compressed_bytes: int
    ratio: float
