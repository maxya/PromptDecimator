from __future__ import annotations

from fastapi.testclient import TestClient

from app import main as app_main
from app.core.ast_guard import ASTSyntaxGuard
from app.main import app

client = TestClient(app)


def _tail_messages(count: int = 3) -> list[dict[str, str]]:
    return [{"role": "user", "content": f"tail {index}"} for index in range(count)]


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_compress_anthropic():
    payload = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 100,
        "messages": [{"role": "user", "content": "hello"}],
    }
    response = client.post("/v1/compress/anthropic", json=payload)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    body = response.json()
    assert "messages" in body
    assert "model" in body


def test_compress_openai():
    payload = {
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": "hello"}],
    }
    response = client.post("/v1/compress/openai", json=payload)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    body = response.json()
    assert "messages" in body
    assert "model" in body


def test_compress_anthropic_with_tool_result():
    long_output = "x" * 2000
    payload = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 100,
        "messages": [
            {
                "role": "user",
                "content": [{"type": "tool_result", "content": long_output}],
            },
            *_tail_messages(),
        ],
    }
    response = client.post("/v1/compress/anthropic", json=payload)
    assert response.status_code == 200
    body = response.json()
    # Tool result should be pruned
    content = body["messages"][0]["content"][0]["content"]
    assert "chars removed" in content


def test_compress_anthropic_preserves_code_block_syntax():
    """Code blocks embedded in message text must survive compression intact."""
    code_payload = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 100,
        "messages": [
            {
                "role": "user",
                "content": (
                    "Here is a function:\n"
                    "```python\n"
                    "def compute(x: int, y: int) -> int:\n"
                    "    # add the values\n"
                    "    result = x + y\n"
                    "    return result\n"
                    "```\n"
                    "Please review it."
                ),
            },
            *_tail_messages(),
        ],
    }
    response = client.post("/v1/compress/anthropic", json=code_payload)
    assert response.status_code == 200
    body = response.json()
    content = body["messages"][0]["content"]
    assert content.startswith("Here is a function:\n```python\n")
    assert content.endswith("\n```\nPlease review it.")
    assert "def compute(" in content
    assert "return result" in content
    assert "# add the values" not in content
    code = content.split("```python\n", 1)[1].split("\n```", 1)[0]
    guard = ASTSyntaxGuard()
    tree = guard.parsers["python"].parse(code.encode())
    assert not tree.root_node.has_error


def test_compress_respects_uncompressed_tail_messages():
    payload = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 100,
        "messages": [
            {"role": "user", "content": "old\n\n\nvalue"},
            {"role": "user", "content": "tail1\n\n\nvalue"},
            {"role": "user", "content": "tail2\n\n\nvalue"},
            {"role": "user", "content": "tail3\n\n\nvalue"},
        ],
    }
    response = client.post("/v1/compress/anthropic", json=payload)
    assert response.status_code == 200
    messages = response.json()["messages"]
    assert messages[0]["content"] == "old\nvalue"
    assert messages[1]["content"] == "tail1\n\n\nvalue"
    assert messages[2]["content"] == "tail2\n\n\nvalue"
    assert messages[3]["content"] == "tail3\n\n\nvalue"


def test_compress_anthropic_list_text_blocks_are_compressed():
    payload = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 100,
        "messages": [
            {
                "role": "user",
                "content": [{"type": "text", "text": "old\n\n\nvalue"}],
            },
            *_tail_messages(),
        ],
    }
    response = client.post("/v1/compress/anthropic", json=payload)
    assert response.status_code == 200
    block = response.json()["messages"][0]["content"][0]
    assert block["text"] == "old\nvalue"


def test_compress_openai_tool_message_pruned():
    payload = {
        "model": "gpt-4o",
        "messages": [
            {"role": "tool", "content": "x" * 2000},
            *_tail_messages(),
        ],
    }
    response = client.post("/v1/compress/openai", json=payload)
    assert response.status_code == 200
    assert "chars removed" in response.json()["messages"][0]["content"]


def test_compress_tool_result_preserves_code_block():
    code = "```python\n" + "x = 1\n" * 500 + "```"
    payload = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 100,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "content": ("prefix output\n" * 100)
                        + code
                        + ("suffix\n" * 100),
                    }
                ],
            },
            *_tail_messages(),
        ],
    }
    response = client.post("/v1/compress/anthropic", json=payload)
    assert response.status_code == 200
    content = response.json()["messages"][0]["content"][0]["content"]
    assert code in content


def test_prune_tool_outputs_disabled(monkeypatch):
    monkeypatch.setattr(
        app_main,
        "_config",
        {
            "compression_profiles": {"max_uncompressed_tail_messages": 0},
            "rulesets": {"prune_tool_outputs": {"enabled": False}},
        },
    )
    long_output = "x" * 2000
    payload = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 100,
        "messages": [
            {
                "role": "user",
                "content": [{"type": "tool_result", "content": long_output}],
            }
        ],
    }
    response = client.post("/v1/compress/anthropic", json=payload)
    assert response.status_code == 200
    content = response.json()["messages"][0]["content"][0]["content"]
    assert content == long_output


def test_disabled_language_passes_through(monkeypatch):
    monkeypatch.setattr(
        app_main,
        "_config",
        {
            "compression_profiles": {"max_uncompressed_tail_messages": 0},
            "rulesets": {"syntax_preserver": {"languages_enabled": ["python"]}},
        },
    )
    code_block = "```javascript\n// keep this comment\nconst x = 1;\n```"
    payload = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 100,
        "messages": [{"role": "user", "content": code_block}],
    }
    response = client.post("/v1/compress/anthropic", json=payload)
    assert response.status_code == 200
    content = response.json()["messages"][0]["content"]
    assert "// keep this comment" in content


def test_compress_anthropic_extra_fields_preserved():
    """Extra Anthropic API fields (tools, temperature) must survive the compression round-trip."""
    payload = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 100,
        "messages": [{"role": "user", "content": "hi"}],
        "temperature": 0.7,
        "tools": [{"name": "search", "description": "web search tool"}],
    }
    response = client.post("/v1/compress/anthropic", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body.get("temperature") == 0.7
    assert "tools" in body


def test_compress_openai_extra_fields_preserved():
    """Extra OpenAI API fields must survive the compression round-trip."""
    payload = {
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": "hi"}],
        "temperature": 0.5,
        "max_tokens": 200,
    }
    response = client.post("/v1/compress/openai", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body.get("temperature") == 0.5
    assert body.get("max_tokens") == 200


def test_compress_anthropic_malformed_json():
    """Malformed JSON must return HTTP 422."""
    response = client.post(
        "/v1/compress/anthropic",
        content=b"not-json",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
