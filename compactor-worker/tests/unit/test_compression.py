from __future__ import annotations

from app.core.compression import (
    prune_tool_result,
    remove_git_diff_hashes,
    strip_duplicate_newlines,
)


def test_strip_duplicate_newlines_basic():
    assert strip_duplicate_newlines("hello\n\n\nworld") == "hello\nworld"


def test_strip_duplicate_newlines_with_whitespace():
    assert strip_duplicate_newlines("hello\n   \nworld") == "hello\nworld"


def test_strip_duplicate_newlines_no_change():
    assert strip_duplicate_newlines("hello\nworld") == "hello\nworld"


def test_remove_git_diff_hashes():
    text = "commit message\nabcdef1234567890abcdef1234567890abcdef12\nother line"
    result = remove_git_diff_hashes(text)
    assert "abcdef1234567890abcdef1234567890abcdef12" not in result
    assert "commit message" in result
    assert "other line" in result


def test_remove_git_diff_hashes_no_match():
    text = "commit message\nshort hash\nother line"
    result = remove_git_diff_hashes(text)
    assert result == text


def test_prune_tool_result_short_content():
    content = "short output"
    assert prune_tool_result(content, max_chars=1000) == content


def test_prune_tool_result_long_content():
    content = "x" * 2000
    result = prune_tool_result(content, max_chars=1000)
    assert len(result) < len(content)
    assert "... [" in result
    assert "chars removed" in result
    assert result.startswith("x" * 500)
    assert result.endswith("x" * 500)


def test_prune_tool_result_exact_boundary():
    content = "x" * 1000
    result = prune_tool_result(content, max_chars=1000)
    assert result == content


def test_prune_tool_result_preserves_fenced_code_block():
    prose = "log line\n" * 200
    code = "```python\nx = 1\n# keep\n```"
    content = prose + code + prose
    result = prune_tool_result(content, max_chars=200)
    assert code in result
    assert "chars removed" in result


def test_prune_tool_result_does_not_truncate_large_code_block():
    code = "```python\n" + "x = 1\n" * 500 + "```"
    result = prune_tool_result(code, max_chars=100)
    assert result == code
