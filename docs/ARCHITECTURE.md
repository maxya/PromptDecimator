# Architecture — PromptDecimator

## Overview

PromptDecimator is a network-transparent reverse proxy that sits between an autonomous AI agent and its cloud LLM provider. It intercepts every outbound request, measures payload size, and routes large payloads through a local compression sidecar before forwarding to the upstream API. The agent requires no code changes — it simply points its `BASE_URL` environment variable at the proxy.

## Stack

| Component | Image / Language | Role |
|-----------|-----------------|------|
| `gateway-proxy` | Go 1.22, Alpine | Reverse proxy, payload routing, streaming relay |
| `compactor-worker` | Python 3.11, FastAPI | AST-safe context compression, heuristic pruning |

No external services, no cloud dependencies, no persistent state.

## Directory Layout

```
prompt-decimator/
├── docker-compose.yml
├── README.md
├── CLAUDE.md
├── config/
│   └── decimator.yaml              # Live config (bind-mounted, no rebuild on change)
├── gateway-proxy/
│   ├── Dockerfile                  # Multi-stage: golang:1.22-alpine → alpine:3.19
│   ├── go.mod
│   ├── go.sum
│   ├── main.go                     # HTTP servers, handler wiring, size gating
│   └── handlers/
│       ├── proxy.go                # Anthropic + OpenAI proxy handlers
│       └── router.go               # Route registration
└── compactor-worker/
    ├── Dockerfile                  # python:3.11-slim
    ├── requirements.txt
    └── app/
        ├── __init__.py
        ├── main.py                 # FastAPI app, endpoint wiring
        ├── core/
        │   ├── compression.py      # Text heuristics, tool trace pruning
        │   └── ast_guard.py        # Tree-sitter AST code insulation
        └── schemas/
            └── payload.py          # Pydantic request/response models
```

## Network Topology

```
┌─────────────────────────────────────────────────────────────────────┐
│  Developer Machine                                                  │
│                                                                     │
│  Agent process                                                      │
│  ANTHROPIC_BASE_URL=http://localhost:8642                           │
│         │                                                           │
│         ▼                                                           │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │  DOCKER COMPOSE NETWORK (decimator-net)                      │   │
│  │                                                              │   │
│  │  gateway-proxy :8642  (AI proxy, host-bound)                 │   │
│  │         │                                                    │   │
│  │         │  payload > 16 000 bytes                            │   │
│  │         ▼                                                    │   │
│  │  compactor-worker :8000  (internal only, not host-bound)     │   │
│  │         │                                                    │   │
│  │         └──────────────────────────────────────────────────► │   │
│  │                  returns optimized payload                   │   │
│  └──────────────────────────────────────────────────────────────┘   │
│         │                                                           │
│         ▼                                                           │
│  api.anthropic.com / api.openai.com / api.openrouter.ai             │
└─────────────────────────────────────────────────────────────────────┘
```

## Five-Stage Request Lifecycle

Every inbound AI request passes through five stages in order.

### Stage 1 — Ingestion

- The agent routes its request to `http://localhost:8642`.
- The Go gateway intercepts POST traffic on `/v1/messages` (Anthropic) or `/v1/chat/completions` (OpenAI-compatible).
- The full request body is read into memory with `io.ReadAll`.

### Stage 2 — Volumetric Gating

- `len(bodyBytes)` is compared to the byte threshold (default: 16 000 bytes ≈ 4 000 tokens at ~4 bytes/token).
- Payloads **under** the threshold bypass the compactor-worker entirely and flush directly to Stage 5. This eliminates latency overhead for short, cheap turns.
- Payloads **over** the threshold proceed to Stage 3.

### Stage 3 — AST Protection & Pruning (Compactor Worker)

The Python sidecar processes the payload in three ordered sub-phases:

**Phase A — Tool Result Compression**
- Walks backwards through the `messages` array.
- Identifies historical `tool_result` content blocks containing verbose terminal output, file dumps, or stack traces.
- Reduces them to a `head_and_tail_digest`: first N and last N characters with a token count summary replacing the middle.
- Configurable via `config/decimator.yaml: rulesets.prune_tool_outputs`.

**Phase B — Code Insulation (AST Guard)**
- Scans all message content for fenced code blocks (` ```lang ... ``` `).
- For each identified code block, builds an Abstract Syntax Tree using Tree-sitter.
- Structural primitives (brackets, semicolons, array keys, indentation, operator tokens) are tagged as immutable — they are excluded from any downstream text compression.
- Falls back to a line-level guard (preserves all non-blank, non-comment lines) for unsupported languages.
- Configurable languages: `python`, `javascript`, `typescript`, `go`.

**Phase C — Text Distillation**
- Runs heuristic compression on natural-language message content **only** (code blocks from Phase B are protected).
- Collapses repeated whitespace and blank lines.
- Removes redundant git diff hash lines.
- Normalizes repeated boilerplate patterns (e.g., identical tool call preambles appearing in multiple turns).

### Stage 4 — Payload Structural Sync

- The optimized message array is validated back through Pydantic models to guarantee it remains a valid Anthropic or OpenAI request schema.
- The compacted JSON payload is returned to the Go gateway.

### Stage 5 — Streaming Asynchronous Delivery

- The Go gateway appends the developer's live API key (passed through from the original request headers) and forwards the request to the upstream provider.
- Streaming responses (`Content-Type: text/event-stream`) are relayed chunk-by-chunk using Go's `http.Flusher`. Each SSE line is written and flushed immediately — the full stream is never buffered.
- Non-streaming responses are buffered, then written to the client in one pass.

## Compression Decision Table

| Payload Size | Worker Called | Phases Run |
|-------------|---------------|-----------|
| ≤ 16 000 bytes | No | None — direct forward |
| > 16 000 bytes, worker reachable | Yes | A + B + C |
| > 16 000 bytes, worker unreachable | No (fail open) | None — direct forward with warning log |

## Go Gateway — Key Design Decisions

**`net/http` + `httputil.ReverseProxy`** for the proxy path. The `Director` function rewrites the target URL; `ModifyResponse` is unused (responses stream directly to the client via the SSE relay loop).

**Streaming relay pattern:**
```go
flusher, _ := w.(http.Flusher)
scanner := bufio.NewScanner(resp.Body)
for scanner.Scan() {
    fmt.Fprintf(w, "%s\n", scanner.Bytes())
    flusher.Flush()
}
```

**Fail-open worker call:**
```go
if len(bodyBytes) > bypassThreshold {
    compressed, err := callWorker(r.Context(), workerURL, bodyBytes)
    if err != nil {
        slog.Warn("worker unreachable, using raw payload", "error", err)
        compressed = bodyBytes   // fail open
    }
    bodyBytes = compressed
}
```

## Python Worker — Key Design Decisions

**FastAPI + Pydantic** for schema validation. Every endpoint receives a typed request model and returns a typed response model. Raw `dict` is never accepted at API boundaries.

**Tree-sitter isolation:** Individual grammar packages (`tree-sitter-python`, `tree-sitter-javascript`, etc.) rather than the deprecated `tree-sitter-languages` monorepo bundle. Each language parser is initialized once at startup and reused across requests.

**Compression is idempotent:** Running the same payload through the worker twice must produce the same output. No randomness, no ML inference — only deterministic heuristics and AST analysis.

## Endpoints

### Gateway Proxy (`gateway-proxy`, port 8642)

| Path | Method | Description |
|------|--------|-------------|
| `/v1/messages` | POST | Anthropic Messages API proxy |
| `/v1/chat/completions` | POST | OpenAI-compatible chat completions proxy |

### Compactor Worker (`compactor-worker`, port 8000 — internal)

| Path | Method | Description |
|------|--------|-------------|
| `/v1/compress/anthropic` | POST | Compress Anthropic-format payload |
| `/v1/compress/openai` | POST | Compress OpenAI-format payload |
| `/health` | GET | Worker readiness check |

## Build Process

### Gateway Proxy (Go)
Two-stage Dockerfile:
1. **Builder** (`golang:1.22-alpine`): `go mod download`, then `CGO_ENABLED=0 go build -ldflags="-s -w"` produces a statically linked binary.
2. **Runtime** (`alpine:3.19`): binary + `ca-certificates`. Final image ~12 MB.

### Compactor Worker (Python)
Single-stage Dockerfile (`python:3.11-slim`):
- `pip install --no-cache-dir -r requirements.txt`
- Tree-sitter grammar packages compile native extensions at install time; `build-essential` is required in the image.

No local Go toolchain or Python interpreter is required on the host — all compilation happens inside Docker.

## Config Schema (`config/decimator.yaml`)

```yaml
server:
  host: "0.0.0.0"
  port: 8000

compression_profiles:
  bypass_threshold_bytes: 16000       # gateway reads this; ~4 000 tokens
  compression_ratio_target: 0.50
  max_uncompressed_tail_messages: 3   # newest N messages are never compressed

rulesets:
  prune_tool_outputs:
    enabled: true
    max_tool_char_limit: 1000
    retention_strategy: "head_and_tail_digest"
  syntax_preserver:
    parse_embedded_markdown_codeblocks: true
    languages_enabled:
      - "python"
      - "javascript"
      - "typescript"
      - "go"
  text_heuristics:
    strip_duplicate_newlines: true
    strip_markdown_images: false
    remove_git_diff_hashes: true
```

## Concurrency Model

- Each inbound HTTP request to the Go gateway is handled in its own goroutine.
- The gateway makes a single synchronous POST to the worker per request (when gating threshold is exceeded). There is no worker connection pool — Go's `http.DefaultTransport` handles keep-alive reuse.
- The Python worker uses Uvicorn async workers; each request is handled as a coroutine. Tree-sitter parsing is CPU-bound and runs synchronously within the coroutine (acceptable for the current load profile; use `asyncio.run_in_executor` if profiling shows contention).
- No shared in-process mutable state in either service.
