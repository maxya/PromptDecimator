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
from app.core.compression import (
    CODE_FENCE_RE,
    compress_text_content,
    prune_tool_result,
)
from app.schemas.payload import (
    AnthropicCompressRequest,
    OpenAICompressRequest,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

_DEFAULT_LANGUAGES = frozenset({"python", "javascript", "typescript", "go"})
_DEFAULT_TAIL_MESSAGES = 3

_guard: ASTSyntaxGuard = ASTSyntaxGuard()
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


def _get_compression_profile() -> dict:
    return _config.get("compression_profiles", {})


def _get_text_heuristics() -> dict:
    return _config.get("rulesets", {}).get("text_heuristics", {})


def _get_tool_config() -> dict:
    return _config.get("rulesets", {}).get("prune_tool_outputs", {})


def _get_enabled_languages() -> set[str]:
    syntax_cfg = _config.get("rulesets", {}).get("syntax_preserver", {})
    languages = syntax_cfg.get("languages_enabled")
    if not isinstance(languages, list) or not languages:
        return set(_DEFAULT_LANGUAGES)
    return {str(lang).lower() for lang in languages}


def _is_language_enabled(language: str) -> bool:
    enabled = _get_enabled_languages()
    normalized = language.strip().lower()
    if normalized == "tsx":
        return "tsx" in enabled or "typescript" in enabled
    return normalized in enabled


def _compress_prose_segment(segment: str, text_cfg: dict) -> str:
    if not segment:
        return ""
    if not segment.strip():
        return "\n" if ("\n" in segment or "\r" in segment) else ""
    compressed = compress_text_content(segment.strip(), text_cfg)
    if segment.lstrip(" \t").startswith(("\n", "\r")):
        compressed = "\n" + compressed
    if segment.rstrip(" \t").endswith(("\n", "\r")):
        compressed = compressed + "\n"
    return compressed


def _compress_text_with_ast_guard(text: str, text_cfg: dict) -> str:
    """Phase B + C: AST-guard code blocks first, then text-distill natural language.

    Code blocks are extracted, compressed with the AST guard (structural tokens
    preserved), and re-inserted. Text heuristics run only on non-code content.
    """
    matches = list(CODE_FENCE_RE.finditer(text))
    if not matches:
        return compress_text_content(text, text_cfg)

    parts: list[str] = []
    last_end = 0
    for match in matches:
        parts.append(_compress_prose_segment(text[last_end : match.start()], text_cfg))
        lang = match.group(1).strip()
        code = match.group(2)
        if _is_language_enabled(lang):
            compressed_code = _guard.isolate_and_compress(code, lang)
        else:
            compressed_code = code
        block = f"```{lang}\n"
        if compressed_code:
            block += f"{compressed_code}\n"
        block += "```"
        parts.append(block)
        last_end = match.end()
    parts.append(_compress_prose_segment(text[last_end:], text_cfg))
    return "".join(parts)


def _compress_tool_result(content: str, max_chars: int, text_cfg: dict) -> str:
    compressed = _compress_text_with_ast_guard(content, text_cfg)
    return prune_tool_result(compressed, max_chars)


def _compress_tool_result_blocks(
    blocks: list[Any], max_chars: int, text_cfg: dict
) -> list[Any]:
    new_blocks: list[Any] = []
    for block in blocks:
        if (
            isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        ):
            block = {
                **block,
                "text": _compress_tool_result(block["text"], max_chars, text_cfg),
            }
        new_blocks.append(block)
    return new_blocks


def _compress_content_blocks(
    blocks: list[Any],
    text_cfg: dict,
    max_chars: int,
    prune_enabled: bool,
) -> list[Any]:
    new_blocks: list[Any] = []
    for block in blocks:
        if not isinstance(block, dict):
            new_blocks.append(block)
            continue
        block_type = block.get("type")
        if block_type == "text" and isinstance(block.get("text"), str):
            block = {
                **block,
                "text": _compress_text_with_ast_guard(block["text"], text_cfg),
            }
        elif block_type == "tool_result" and prune_enabled:
            inner = block.get("content", "")
            if isinstance(inner, str):
                block = {
                    **block,
                    "content": _compress_tool_result(inner, max_chars, text_cfg),
                }
            elif isinstance(inner, list):
                block = {
                    **block,
                    "content": _compress_tool_result_blocks(inner, max_chars, text_cfg),
                }
        new_blocks.append(block)
    return new_blocks


def _compress_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tool_cfg = _get_tool_config()
    text_cfg = _get_text_heuristics()
    profile = _get_compression_profile()
    max_chars = tool_cfg.get("max_tool_char_limit", 1000)
    prune_enabled = bool(tool_cfg.get("enabled", True))

    try:
        tail_count = max(
            0,
            int(profile.get("max_uncompressed_tail_messages", _DEFAULT_TAIL_MESSAGES)),
        )
    except (TypeError, ValueError):
        tail_count = _DEFAULT_TAIL_MESSAGES
    compress_until = max(0, len(messages) - tail_count)

    result = []
    for index, msg in enumerate(messages):
        if index >= compress_until:
            result.append(msg)
            continue
        content = msg.get("content")
        if isinstance(content, str):
            # Phase B + C: protect code blocks, then distill natural language.
            # OpenAI tool-role outputs get the same Phase A pruning as Anthropic
            # tool_result blocks.
            if prune_enabled and msg.get("role") == "tool":
                new_content = _compress_tool_result(content, max_chars, text_cfg)
            else:
                new_content = _compress_text_with_ast_guard(content, text_cfg)
            msg = {**msg, "content": new_content}
        elif isinstance(content, list):
            # Phase A + B + C for list-form content blocks
            msg = {
                **msg,
                "content": _compress_content_blocks(
                    content, text_cfg, max_chars, prune_enabled
                ),
            }
        result.append(msg)
    return result


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.post("/v1/compress/anthropic")
async def compress_anthropic(body: AnthropicCompressRequest) -> Response:
    # Returns the full compressed Anthropic request body — same schema as input.
    # The Go gateway forwards this directly to api.anthropic.com without further parsing.
    original = body.model_dump_json(exclude_unset=True).encode()
    messages = _compress_messages(
        [m.model_dump(exclude_unset=True) for m in body.messages]
    )
    compressed_body = {**body.model_dump(exclude_unset=True), "messages": messages}
    compressed = json.dumps(
        compressed_body, ensure_ascii=False, separators=(",", ":")
    ).encode()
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
    original = body.model_dump_json(exclude_unset=True).encode()
    messages = _compress_messages(
        [m.model_dump(exclude_unset=True) for m in body.messages]
    )
    compressed_body = {**body.model_dump(exclude_unset=True), "messages": messages}
    compressed = json.dumps(
        compressed_body, ensure_ascii=False, separators=(",", ":")
    ).encode()
    ratio = len(compressed) / len(original) if original else 1.0
    logger.info(
        "openai compression: %d → %d bytes (%.2f)",
        len(original),
        len(compressed),
        ratio,
    )
    return Response(content=compressed, media_type="application/json")
