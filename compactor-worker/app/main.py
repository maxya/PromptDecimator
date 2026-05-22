from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI
from fastapi.responses import Response

from app.core.ast_guard import ASTSyntaxGuard
from app.core.compression import compress_text_content, prune_tool_result
from app.schemas.payload import AnthropicCompressRequest, OpenAICompressRequest

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

_guard: ASTSyntaxGuard
_config: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _guard, _config
    config_path = Path("/app/config/decimator.yaml")
    if config_path.exists():
        with config_path.open() as f:
            _config = yaml.safe_load(f) or {}
    else:
        logger.warning("config not found at %s, using defaults", config_path)
        _config = {}
    _guard = ASTSyntaxGuard()
    logger.info("compactor-worker ready")
    yield


app = FastAPI(lifespan=lifespan)


def _get_text_heuristics() -> dict:
    return _config.get("rulesets", {}).get("text_heuristics", {})


def _get_tool_config() -> dict:
    return _config.get("rulesets", {}).get("prune_tool_outputs", {})


def _compress_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tool_cfg = _get_tool_config()
    text_cfg = _get_text_heuristics()
    max_chars = tool_cfg.get("max_tool_char_limit", 1000)
    result = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            msg = {**msg, "content": compress_text_content(content, text_cfg)}
        elif isinstance(content, list):
            new_content = []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    inner = block.get("content", "")
                    if isinstance(inner, str):
                        block = {
                            **block,
                            "content": prune_tool_result(inner, max_chars),
                        }
                new_content.append(block)
            msg = {**msg, "content": new_content}
        result.append(msg)
    return result


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.post("/v1/compress/anthropic")
async def compress_anthropic(body: AnthropicCompressRequest) -> Response:
    # Returns the full compressed Anthropic request body — same schema as input.
    # The Go gateway forwards this directly to api.anthropic.com without further parsing.
    original = body.model_dump_json().encode()
    messages = _compress_messages([m.model_dump() for m in body.messages])
    compressed_body = {**body.model_dump(), "messages": messages}
    compressed = json.dumps(compressed_body).encode()
    ratio = len(compressed) / len(original) if original else 1.0
    logger.info(
        "anthropic compression: %d → %d bytes (%.2f)",
        len(original),
        len(compressed),
        ratio,
    )
    return Response(content=compressed, media_type="application/json")


@app.post("/v1/compress/openai")
async def compress_openai(body: OpenAICompressRequest) -> Response:
    # Returns the full compressed OpenAI-compatible request body.
    original = body.model_dump_json().encode()
    messages = _compress_messages([m.model_dump() for m in body.messages])
    compressed_body = {**body.model_dump(), "messages": messages}
    compressed = json.dumps(compressed_body).encode()
    ratio = len(compressed) / len(original) if original else 1.0
    logger.info(
        "openai compression: %d → %d bytes (%.2f)",
        len(original),
        len(compressed),
        ratio,
    )
    return Response(content=compressed, media_type="application/json")
