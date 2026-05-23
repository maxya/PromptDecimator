from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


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
            }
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
            }
        ],
    }
    response = client.post("/v1/compress/anthropic", json=code_payload)
    assert response.status_code == 200
    body = response.json()
    content = body["messages"][0]["content"]
    assert "def compute(" in content
    assert "return result" in content
    # Structural tokens must not be stripped
    assert "(" in content
    assert ")" in content
    assert ":" in content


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
