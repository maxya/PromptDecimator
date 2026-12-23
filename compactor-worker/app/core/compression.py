from __future__ import annotations

import re

# Matches fenced code blocks: ```lang\n ... ``` (with optional CRLF line endings).
# Non-greedy so nested/adjacent fences parse correctly; captures the block without
# the newline immediately preceding the closing fence so it can be reconstructed.
CODE_FENCE_RE = re.compile(r"```([^\r\n`]*)\r?\n(.*?)\r?\n?```", re.DOTALL)


def strip_duplicate_newlines(text: str) -> str:
    return re.sub(r"\n\s*\n", "\n", text)


def remove_git_diff_hashes(text: str) -> str:
    # Remove lines that are exclusively a 40-character hex string (git commit hashes)
    return re.sub(r"^[0-9a-f]{40}\s*$", "", text, flags=re.MULTILINE)


def _prune_plain(content: str, max_chars: int) -> str:
    """Prune plain text to a head + tail digest without touching code fences."""
    if len(content) <= max_chars:
        return content
    max_chars = max(0, max_chars)
    half = max_chars // 2
    head = content[:half]
    tail = content[-half:] if half > 0 else ""
    removed = len(content) - len(head) - len(tail)
    return f"{head}\n... [{removed} chars removed] ...\n{tail}"


def prune_tool_result(content: str, max_chars: int = 1000) -> str:
    """Reduce a long tool result to head + tail with a summary marker in the middle.

    Fenced code blocks are preserved intact: only prose segments are pruned. This
    prevents truncation from cutting through a code block and corrupting syntax.
    """
    if len(content) <= max_chars:
        return content

    matches = list(CODE_FENCE_RE.finditer(content))
    if not matches:
        return _prune_plain(content, max_chars)

    segments: list[tuple[bool, str]] = []
    last_end = 0
    for match in matches:
        if match.start() > last_end:
            segments.append((False, content[last_end : match.start()]))
        segments.append((True, match.group(0)))
        last_end = match.end()
    if last_end < len(content):
        segments.append((False, content[last_end:]))

    prose_count = sum(1 for is_code, seg in segments if not is_code and seg)
    prose_budget = max_chars // max(1, prose_count) if prose_count else 0
    parts: list[str] = []
    for is_code, segment in segments:
        if is_code:
            parts.append(segment)
        else:
            parts.append(_prune_plain(segment, prose_budget))
    return "".join(parts)


def compress_text_content(text: str, config: dict) -> str:
    """Apply heuristic text compression to natural-language content."""
    if config.get("strip_duplicate_newlines", True):
        text = strip_duplicate_newlines(text)
    if config.get("remove_git_diff_hashes", True):
        text = remove_git_diff_hashes(text)
    return text.strip()
