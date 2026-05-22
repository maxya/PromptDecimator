from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class AnthropicMessage(BaseModel):
    role: str
    content: str | list[dict[str, Any]]


class AnthropicCompressRequest(BaseModel):
    model: str
    messages: list[AnthropicMessage]
    max_tokens: int
    system: str | None = None


class OpenAIMessage(BaseModel):
    role: str
    content: str | list[dict[str, Any]] | None = None


class OpenAICompressRequest(BaseModel):
    model: str
    messages: list[OpenAIMessage]
    stream: bool = False


class CompressResponse(BaseModel):
    messages: list[dict[str, Any]]
    original_bytes: int
    compressed_bytes: int
    ratio: float
