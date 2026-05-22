from __future__ import annotations

import re


def strip_duplicate_newlines(text: str) -> str:
    return re.sub(r"\n\s*\n", "\n", text)


def remove_git_diff_hashes(text: str) -> str:
    # Remove lines that are exclusively a 40-character hex string (git commit hashes)
    return re.sub(r"^[0-9a-f]{40}\s*$", "", text, flags=re.MULTILINE)


def prune_tool_result(content: str, max_chars: int = 1000) -> str:
    """Reduce a long tool result to head + tail with a summary marker in the middle."""
    if len(content) <= max_chars:
        return content
    half = max_chars // 2
    head = content[:half]
    tail = content[-half:]
    removed = len(content) - max_chars
    return f"{head}\n... [{removed} chars removed] ...\n{tail}"


def compress_text_content(text: str, config: dict) -> str:
    """Apply heuristic text compression to natural-language content."""
    if config.get("strip_duplicate_newlines", True):
        text = strip_duplicate_newlines(text)
    if config.get("remove_git_diff_hashes", True):
        text = remove_git_diff_hashes(text)
    return text.strip()
