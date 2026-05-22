# Tests — PromptDecimator

## Test Strategy

PromptDecimator has two test layers, one per service:

| Layer | Service | Tool | What it covers |
|-------|---------|------|---------------|
| **Unit** | Go gateway | `go test` (stdlib) | Byte gating logic, URL construction, worker call path, header copying |
| **Unit** | Python worker | `pytest` | Text heuristics, AST guard, tool trace pruning, Pydantic schema validation |
| **Integration** | Python worker | `pytest` + `httpx.AsyncClient` | FastAPI endpoints with real Tree-sitter parsing against inline payloads |
| **End-to-end** | Full stack | Manual curl checklist | Full proxy path with real agent traffic |

No mocking of Tree-sitter. Integration tests run real parser instances — this is the only way to verify that compressed code blocks still parse correctly.

---

## Running Tests

### Go Gateway

```bash
# All unit tests
cd gateway-proxy && go test ./... -v

# With race detector
cd gateway-proxy && go test -race ./... -v

# Single test function
cd gateway-proxy && go test ./... -run TestBypassGating -v

# Vet
cd gateway-proxy && go vet ./...

# Lint (requires golangci-lint v2.12.2)
cd gateway-proxy && golangci-lint run ./...
```

### Python Worker

```bash
# Install all deps (prod + dev) into .venv — first time or after pyproject.toml changes
cd compactor-worker && uv sync

# All tests
cd compactor-worker && uv run pytest -v

# Unit tests only (fast, no HTTP)
cd compactor-worker && uv run pytest tests/unit/ -v

# Integration tests (spins up FastAPI via TestClient)
cd compactor-worker && uv run pytest tests/integration/ -v

# With coverage
cd compactor-worker && uv run pytest --cov=app --cov-report=term-missing

# Lint
cd compactor-worker && uv run black --check app/ tests/
cd compactor-worker && uv run isort --check-only app/ tests/

# Add a dependency (updates pyproject.toml + uv.lock)
cd compactor-worker && uv add some-package

# Add a dev-only dependency
cd compactor-worker && uv add --dev some-package
```

---

## Test File Layout

### Go Gateway

```
gateway-proxy/
├── main_test.go              # bypassGating, callWorker error path
└── handlers/
    ├── proxy_test.go         # handler routing, header forwarding, stream relay
    └── router_test.go        # route registration
```

### Python Worker

```
compactor-worker/
└── tests/
    ├── unit/
    │   ├── test_compression.py    # text heuristics, tool trace pruning
    │   ├── test_ast_guard.py      # code block isolation, AST protection invariants
    │   └── test_schemas.py        # Pydantic model validation, edge cases
    └── integration/
        ├── test_anthropic_endpoint.py   # POST /v1/compress/anthropic
        ├── test_openai_endpoint.py      # POST /v1/compress/openai
        └── test_health.py               # GET /health
```

---

## Writing Go Unit Tests

Table-driven tests for any function with multiple input cases.

```go
func TestBypassGating(t *testing.T) {
    tests := []struct {
        name        string
        bodySize    int
        wantBypass  bool
    }{
        {"under threshold", 15999, true},
        {"at threshold", 16000, true},
        {"over threshold", 16001, false},
    }
    for _, tt := range tests {
        t.Run(tt.name, func(t *testing.T) {
            body := make([]byte, tt.bodySize)
            got := shouldBypass(body)
            if got != tt.wantBypass {
                t.Errorf("shouldBypass(%d bytes) = %v, want %v", tt.bodySize, got, tt.wantBypass)
            }
        })
    }
}
```

---

## Writing Python Unit Tests

Use `pytest` with plain `assert`. Table-driven tests via `@pytest.mark.parametrize`.

```python
import pytest
from app.core.compression import strip_duplicate_newlines, prune_tool_result

@pytest.mark.parametrize("input_text,expected", [
    ("a\n\n\nb", "a\nb"),
    ("a\nb", "a\nb"),
    ("a\n\n\n\n\nb", "a\nb"),
    ("", ""),
])
def test_strip_duplicate_newlines(input_text: str, expected: str) -> None:
    assert strip_duplicate_newlines(input_text) == expected


def test_prune_tool_result_truncates_long_output() -> None:
    long_output = "x" * 5000
    result = prune_tool_result(long_output, max_chars=1000)
    assert len(result) < len(long_output)
    assert "..." in result or "[truncated" in result


def test_prune_tool_result_preserves_short_output() -> None:
    short_output = "exit code 0\nall tests passed"
    result = prune_tool_result(short_output, max_chars=1000)
    assert result == short_output
```

---

## Writing Python AST Guard Tests

AST guard tests must verify the invariant: **compressed code must parse without errors**.

```python
import tree_sitter_python as tspython
from tree_sitter import Language, Parser
from app.core.ast_guard import ASTSyntaxGuard

PY_LANGUAGE = Language(tspython.language())

def _parses_without_error(code: str) -> bool:
    parser = Parser(PY_LANGUAGE)
    tree = parser.parse(code.encode())
    return not tree.root_node.has_error


def test_ast_guard_preserves_python_syntax() -> None:
    guard = ASTSyntaxGuard()
    code = """
def compute(x: int, y: int) -> int:
    # This is a comment
    result = x + y
    return result
"""
    compressed = guard.isolate_and_compress(code, "python")
    assert _parses_without_error(compressed), "compressed code fails to parse"


def test_ast_guard_never_strips_structural_tokens() -> None:
    guard = ASTSyntaxGuard()
    code = "data = {'key': [1, 2, 3]}\nresult = data['key'][0]"
    compressed = guard.isolate_and_compress(code, "python")
    assert "{" in compressed
    assert "}" in compressed
    assert "[" in compressed
    assert "]" in compressed


def test_ast_guard_passthrough_on_unsupported_language() -> None:
    guard = ASTSyntaxGuard()
    code = "some unknown language { } ; !"
    result = guard.isolate_and_compress(code, "cobol")
    assert result == code   # must pass through unmodified
```

---

## Writing Python Integration Tests

Use FastAPI's `TestClient` (synchronous) or `httpx.AsyncClient` for async endpoints.

```python
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

ANTHROPIC_PAYLOAD = {
    "model": "claude-3-5-haiku-20241022",
    "max_tokens": 1024,
    "messages": [
        {"role": "user", "content": "Hello"},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_01",
                    "content": "x" * 3000,   # long tool output
                }
            ],
        },
        {"role": "user", "content": "What did it say?"},
    ],
}


def test_compress_anthropic_returns_200() -> None:
    response = client.post("/v1/compress/anthropic", json=ANTHROPIC_PAYLOAD)
    assert response.status_code == 200


def test_compress_anthropic_reduces_payload() -> None:
    import json
    original_size = len(json.dumps(ANTHROPIC_PAYLOAD))
    response = client.post("/v1/compress/anthropic", json=ANTHROPIC_PAYLOAD)
    assert response.status_code == 200
    data = response.json()
    assert data["compressed_bytes"] < original_size
    assert data["ratio"] < 1.0


def test_health_endpoint() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
```

---

## What to Test

### Go Gateway

| Function / Behavior | Test cases |
|--------------------|-----------|
| `shouldBypass` | below threshold, at threshold, above threshold |
| `callWorker` | successful response, worker unreachable → fail open, worker returns non-200 → fail open |
| Header copying | `x-api-key` forwarded, `Host` not forwarded from original |
| Anthropic routing | `/v1/messages` → `api.anthropic.com` |
| OpenAI routing | `/v1/chat/completions` → `api.openai.com` |
| Body re-assembly | `Content-Length` matches actual body after compression |

### Python Worker — Unit

| Function | Test cases |
|----------|-----------|
| `strip_duplicate_newlines` | 2+ blank lines → 1; single blank → unchanged; no blanks → unchanged; empty string |
| `remove_git_diff_hashes` | line with 40-char hex hash removed; line without hash preserved |
| `prune_tool_result` | output longer than limit → truncated with marker; output shorter → unchanged; empty |
| `isolate_code_blocks` | returns list of `(start, end, lang, content)` tuples from fenced blocks; no blocks → empty list |
| `isolate_and_compress` (AST guard) | comment lines stripped; blank lines stripped; structural tokens preserved; unsupported lang → passthrough |
| Pydantic models | valid Anthropic payload parses; missing required field raises `ValidationError`; OpenAI payload with `stream: true` parses |

### Python Worker — Integration

| Scenario | Expected outcome |
|----------|-----------------|
| POST `/v1/compress/anthropic` with large tool result | `compressed_bytes < original_bytes`, all messages preserved |
| POST `/v1/compress/anthropic` with code block | compressed output parses under Tree-sitter without errors |
| POST `/v1/compress/anthropic` with payload under threshold | still returns 200 (worker compresses regardless; gating is in Go gateway) |
| POST `/v1/compress/openai` with large history | `compressed_bytes < original_bytes` |
| GET `/health` | `{"status": "ok"}` |
| POST with malformed JSON | HTTP 422 with validation error detail |

---

## Test Data Conventions

- Use minimal, deterministic payloads. Real provider JSON payloads should be inline string literals or small fixtures, not loaded from external files.
- For tool result pruning tests, use very long strings (`"x" * 3000`) to trigger truncation reliably without depending on threshold config values.
- For compression ratio assertions, use `assert ratio < 1.0` not `assert ratio < 0.6` — exact ratios depend on config and should not be hardcoded in tests.
- Never call an external API in tests. All tests are fully offline.

---

## Manual Verification Checklist

Before declaring any feature complete, run through these steps against a live stack:

```bash
# Stack is healthy
docker compose ps

# Worker health
curl -s http://localhost:8000/health
# → {"status":"ok"}

# Test short payload (should bypass worker — check gateway logs show no worker call)
curl -s http://localhost:8642/v1/messages \
  -H "x-api-key: $ANTHROPIC_API_KEY" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{"model":"claude-haiku-4-5","max_tokens":10,"messages":[{"role":"user","content":"Say: ok"}]}'

# Test large payload compression (build a payload > 16 000 bytes):
python3 -c "
import json, sys
payload = {
  'model': 'claude-haiku-4-5',
  'max_tokens': 100,
  'messages': [{'role': 'user', 'content': 'x' * 20000}]
}
print(json.dumps(payload))
" > /tmp/large_payload.json

curl -s http://localhost:8642/v1/messages \
  -H "x-api-key: $ANTHROPIC_API_KEY" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d @/tmp/large_payload.json

# Check worker logs to confirm compression ran
docker compose logs compactor-worker | tail -20

# Check gateway logs to confirm worker was called
docker compose logs gateway-proxy | tail -20
```

---

## CI Pipeline

`.github/workflows/ci.yml` runs three jobs in order: **test-go → test-python → docker-build**.

### test-go job (Go 1.26)
1. `go mod download`
2. `go vet ./...`
3. `golangci-lint run ./...` (v2.12.2, config from `gateway-proxy/.golangci.yml`)
4. `go test -race ./... -v`
5. Trivy vulnerability scan (CRITICAL + HIGH, exit-code 1)

### test-python job (Python 3.14, uv 0.11.16)
1. `astral-sh/setup-uv` installs uv and restores the uv cache keyed on `uv.lock`
2. `uv sync --frozen` — installs all deps including dev group into `.venv`
3. `uv run black --check app/ tests/`
4. `uv run isort --check-only app/ tests/`
5. `uv run pytest tests/unit/ -v`
6. `uv run pytest tests/integration/ -v`
7. Trivy vulnerability scan (CRITICAL + HIGH, exit-code 1)

### docker-build job
1. `docker compose build` — verifies full multi-service build

The `docker-build` job has `needs: [test-go, test-python]` and only runs after both test jobs pass. All steps in all jobs must pass for the pipeline to succeed.

---

## Local CI Verification with `act`

Use [act](https://github.com/nektos/act) to run the GitHub Actions CI pipeline locally before pushing. This catches CI failures without burning a workflow run.

### Install

```bash
# macOS
brew install act

# Linux
curl https://raw.githubusercontent.com/nektos/act/master/install.sh | sudo bash
```

### Run the full pipeline

```bash
# Run all CI jobs (test-go, test-python, docker-build)
act -j test-go
act -j test-python
act -j docker-build
```

### Run a single job

```bash
# Go lint + tests + Trivy scan only
act -j test-go

# Python lint + tests + Trivy scan only
act -j test-python

# Docker build only (requires test-go and test-python to pass first)
act -j docker-build
```

### Common flags

| Flag | Purpose |
|------|---------|
| `-j <job>` | Run a specific job |
| `--container-architecture linux/amd64` | Force amd64 on Apple Silicon |
| `-P ubuntu-latest=catthehacker/ubuntu:act-latest` | Use full-size runner image (needed for Docker-in-Docker) |
| `--dryrun` | Print execution plan without running |

### Apple Silicon note

On M-series Macs, the Docker-in-Docker step in the `docker-build` job may require the amd64 runner image:

```bash
act -j docker-build -P ubuntu-latest=catthehacker/ubuntu:act-latest --container-architecture linux/amd64
```

### When to run `act`

- After any change to `.github/workflows/ci.yml`
- After adding new Go packages or Python modules
- After changing `go.mod` or `pyproject.toml` / `uv.lock`
- Before opening a PR — ensures CI will pass on first run
