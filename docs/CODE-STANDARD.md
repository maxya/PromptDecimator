# Code Standards — PromptDecimator

This document covers both services: the **Go gateway** (`gateway-proxy/`) and the **Python worker** (`compactor-worker/`). Each section is labelled.

---

## Go — Language & Toolchain

- **Go 1.26+** — use range-over-integer (`for i := range n`), `any` instead of `interface{}`.
- All compilation happens inside Docker; no local Go toolchain is required.
- Module path: `github.com/prompt-decimator/gateway-proxy`

---

## Go — Formatting

**`gofmt` is non-negotiable.** Every committed file must be `gofmt`-clean. Run it automatically via your editor or a pre-commit hook.

**Line length.** No hard limit. Prefer lines that fit in a terminal without horizontal scrolling; never break a clean expression to meet an arbitrary column count.

---

## Go — Package Structure

| Package | Responsibility |
|---------|---------------|
| `main` (`gateway-proxy/main.go`) | HTTP server setup, handler wiring, size gating, worker call |
| `handlers` (`gateway-proxy/handlers/`) | Anthropic and OpenAI proxy handler functions |

Keep `main.go` thin. Business logic that can be unit-tested without an HTTP server belongs in `handlers/`.

---

## Go — Naming

Use `MixedCaps` or `mixedCaps`. Never use underscores in Go identifiers.

| Item | Convention | Example |
|------|-----------|---------|
| Packages | lowercase, single word | `handlers` |
| Exported types | PascalCase | `ProxyGateway` |
| Exported functions/methods | PascalCase | `HandleAnthropicProxy`, `NewProxyGateway` |
| Unexported functions | camelCase | `callWorker`, `streamResponse` |
| Unexported constants | camelCase | `bypassThreshold`, `anthropicUpstream` |
| Acronyms | consistent case | `URL`, `SSE`, `HTTP` (exported); `url`, `sse` (unexported) |

Do not use `Get` prefix for getters. One-method interfaces take the method name plus `-er` suffix.

---

## Go — Error Handling

Error strings must be lowercase, no trailing punctuation — they are embedded in larger messages via `%w`.

```go
// Good
return fmt.Errorf("worker call failed: %w", err)
return fmt.Errorf("read request body: %w", err)

// Bad
return fmt.Errorf("Worker call Failed. %w", err)
```

Wrap errors at every package/abstraction boundary:
```go
if err := client.Ping(ctx).Err(); err != nil {
    return nil, fmt.Errorf("worker health check: %w", err)
}
```

**Fail open on worker errors.** Infrastructure errors (worker timeout, parse failure) must log a warning and forward the raw payload. Never block a request because the compression sidecar is unavailable.

```go
compressed, err := callWorker(r.Context(), p.WorkerURL, bodyBytes)
if err != nil {
    slog.Warn("compactor worker unreachable, forwarding raw payload", "error", err)
    compressed = bodyBytes
}
```

`panic` is not used in the hot path. `log.Fatalf` at startup for unrecoverable config errors only.

---

## Go — Logging

Use `log/slog` for all structured operational logs. Never use `fmt.Println`, `fmt.Printf`, or the `log` package for operational messages.

```go
import "log/slog"

// Startup only
log.Fatalf("failed to load config: %v", err)

// Operational
slog.Info("gateway listening", "port", port)
slog.Info("compressing payload", "bytes", len(bodyBytes))
slog.Warn("worker unreachable, falling back", "error", err)
slog.Error("upstream request failed", "status", resp.StatusCode)
```

**Never log API key values.** `x-api-key`, `Authorization`, and equivalent headers must never appear in any log line.

---

## Go — Context Propagation

Every outbound HTTP call must receive the request's context. Never use `context.Background()` in the hot path.

```go
// Good — cancellation propagates from the client
req, _ := http.NewRequestWithContext(r.Context(), http.MethodPost, workerURL, body)

// Bad — client disconnect or timeout not honored
req, _ := http.NewRequestWithContext(context.Background(), ...)
```

---

## Go — HTTP Handlers

- Read the full body with `io.ReadAll`, then close `r.Body` immediately.
- Copy upstream headers by iterating `r.Header` — skip `Host` and `Content-Length` (Go's `http.Client` rebuilds these).
- Set `outReq.ContentLength` explicitly after body modification.
- Never set `Transfer-Encoding: chunked` manually — Go handles this.
- Use `httputil.NewSingleHostReverseProxy` with a `Director` function for upstream forwarding. Do not set `r.Header["Host"]` directly; set `outReq.Host` in the `Director`.

```go
remote, _ := url.Parse("https://api.anthropic.com")
proxy := httputil.NewSingleHostReverseProxy(remote)
proxy.Director = func(req *http.Request) {
    req.URL.Scheme = remote.Scheme
    req.URL.Host = remote.Host
    req.Host = remote.Host
}
```

---

## Go — Streaming (SSE)

- Use `bufio.NewReaderSize(body, 4096)` and read line-by-line.
- Write each line to `w` and call `flusher.Flush()` before reading the next line.
- Never buffer the full stream before writing.

---

## Go — Security

- **No SSRF** — upstream target URLs (`api.anthropic.com`, `api.openai.com`) are hardcoded constants, never derived from user-supplied headers or body fields.
- **No body size DoS** — use `http.MaxBytesReader` to cap request body size.
- **No API key logging** — scan for any `slog` call that references header map values; none should print auth headers.
- **CORS** — the gateway proxy port (8642) must not set permissive CORS headers. There is no admin API in the initial release.

---

## Go — Docker

- Multi-stage build: `golang:1.26-alpine` (builder) → `alpine:3.23` (runtime).
- Build flags: `CGO_ENABLED=0 GOOS=linux go build -ldflags="-s -w"` — statically linked, stripped binary.
- Runtime image must include `ca-certificates` (TLS to upstream providers).
- Do not `COPY` source into the runtime image — only the binary.

---

## Go — Git Workflow

Conventional Commits: `type(scope): message`

Types: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `perf`

Examples:
```
feat(gateway): add OpenRouter routing support
fix(streaming): handle partial SSE chunks across buffer boundaries
perf(gating): short-circuit byte count before JSON parse
docs(architecture): document fail-open worker error path
```

---

## Python — Language & Toolchain

- **Python 3.14** inside Docker. No local Python runtime required — `uv` manages it.
- **uv** (v0.11.16) for all dependency management: installation, virtual environments, and running tools. Never use bare `pip` or `python -m pip` anywhere in this project.
- **`pyproject.toml`** is the single source of truth for all dependencies (production under `[project].dependencies`, dev under `[dependency-groups].dev`). There is no `requirements.txt` or `requirements-dev.txt`.
- **`uv.lock`** is the lockfile — always committed to version control. Generated and updated with `uv lock`. Never hand-edit it.
- **`.venv/`** lives inside `compactor-worker/` and is created automatically by `uv sync`. It is gitignored and never committed.
- **FastAPI** + **Uvicorn** for the HTTP layer.
- **Pydantic v2** for all request/response schema validation.
- **tree-sitter** with individual grammar packages (`tree-sitter-python`, `tree-sitter-javascript`, `tree-sitter-typescript`, `tree-sitter-go`) — do **not** use the deprecated `tree-sitter-languages` monorepo bundle.

---

## Python — Formatting & Style

- **Black** for formatting. Every committed file must be Black-clean.
- **isort** for import sorting. Standard library → third-party → internal.
- Line length: 88 (Black default).
- Type annotations on all function signatures. Use `from __future__ import annotations` for forward references.

```python
from __future__ import annotations

def compress_messages(
    messages: list[dict],
    config: CompressionConfig,
) -> list[dict]:
    ...
```

---

## Python — Package Structure

| Module | Responsibility |
|--------|---------------|
| `app/main.py` | FastAPI app instantiation, route registration, lifespan events |
| `app/core/compression.py` | Text heuristics, tool result pruning, whitespace normalization |
| `app/core/ast_guard.py` | Tree-sitter parser initialization, code block isolation, AST-safe compression |
| `app/schemas/payload.py` | Pydantic models for Anthropic and OpenAI message formats |

---

## Python — Naming

PEP 8 throughout. No Hungarian notation, no type prefixes.

| Item | Convention | Example |
|------|-----------|---------|
| Modules | `snake_case` | `ast_guard`, `compression` |
| Classes | `PascalCase` | `ASTSyntaxGuard`, `CompressionConfig` |
| Functions/methods | `snake_case` | `compress_messages`, `isolate_code_blocks` |
| Constants | `UPPER_SNAKE_CASE` | `BYPASS_THRESHOLD_BYTES`, `SUPPORTED_LANGUAGES` |
| Pydantic fields | `snake_case` | `max_tool_char_limit` |

---

## Python — Pydantic Models

Every API endpoint must use typed Pydantic request and response models. Never accept or return raw `dict` at the endpoint boundary.

```python
from pydantic import BaseModel

class AnthropicMessage(BaseModel):
    role: str
    content: str | list[dict]

class AnthropicCompressRequest(BaseModel):
    model: str
    messages: list[AnthropicMessage]
    max_tokens: int
    system: str | None = None

class CompressResponse(BaseModel):
    messages: list[AnthropicMessage]
    original_bytes: int
    compressed_bytes: int
    ratio: float
```

---

## Python — Error Handling

Use FastAPI's `HTTPException` for endpoint errors. Use Python's standard exception hierarchy for internal errors — never raise bare `Exception`.

```python
from fastapi import HTTPException

@app.post("/v1/compress/anthropic")
async def compress_anthropic(body: AnthropicCompressRequest) -> CompressResponse:
    try:
        result = compressor.compress(body)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return result
```

Log exceptions with `logging.exception` (which includes the traceback) or structured JSON logging — not bare `print`.

---

## Python — AST Guard Rules

These invariants must hold for every invocation of `ASTSyntaxGuard`:

1. All text inside a fenced code block (` ```lang ... ``` `) must be extracted before any text heuristics run.
2. The extracted code blocks are passed to Tree-sitter. Structural tokens (brackets, semicolons, indentation, operator tokens) identified by the AST must not be removed.
3. If Tree-sitter fails to parse a block (syntax error in input, unsupported language), the block is passed through **unmodified**. Never discard code on parse failure.
4. After text compression runs on non-code content, code blocks are re-inserted at their original positions.
5. The final output must parse without errors under the same Tree-sitter grammar used for protection.

Inline comment stripping (lines starting with `#`, `//`, `/*`, `*`) is permitted only on lines that contain **only** a comment — never strip a trailing comment from a line of code.

---

## Python — Logging

Use the standard library `logging` module with structured output. Configure at startup in `app/main.py`. Never use bare `print` for operational output.

```python
import logging

logger = logging.getLogger(__name__)

logger.info("compression complete", extra={"original": orig, "compressed": comp, "ratio": ratio})
logger.warning("tree-sitter parse failed for language %s, passing through", lang)
logger.error("unexpected compression error", exc_info=True)
```

**Never log message content from user payloads.** Log only metadata: byte counts, compression ratios, message counts, model name.

---

## Python — Config Loading

Config is loaded from `config/decimator.yaml` at worker startup using PyYAML. Fail fast with a clear error if required fields are missing.

```python
import yaml
from pathlib import Path

def load_config(path: str = "/app/config/decimator.yaml") -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"config not found at {path}")
    with p.open() as f:
        return yaml.safe_load(f)
```

---

## Python — Docker

- Base image: `python:3.14-slim`.
- Install `uv` by copying from the pinned official image: `COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv`.
- Install production deps with `uv sync --frozen --no-dev` (reads `uv.lock` for reproducibility; `--frozen` prevents any lockfile mutation inside the build).
- Install `build-essential` for Tree-sitter native extension compilation (required at `uv sync` time).
- Copy `pyproject.toml` and `uv.lock` before copying app code — this maximises Docker layer caching.
- Run as `nobody`; add `USER nobody` before `CMD`.
- Launch the server directly from the synced virtualenv with `CMD ["/app/.venv/bin/uvicorn", ...]` — avoids `uv run` needing a writable cache directory as `nobody`.
