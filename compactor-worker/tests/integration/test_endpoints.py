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
