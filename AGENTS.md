# AGENTS.md — PromptDecimator

This file is the **primary instruction source for AI agents** working on this project. Read this before making any code changes.

Full documentation lives in `docs/`. This file is the synthesized quick-reference.

## Project Overview

PromptDecimator is a **network-transparent reverse compression proxy** for AI coding agents. It intercepts outbound requests, compresses payloads exceeding 16 000 bytes via a local sidecar, and forwards them upstream — all without any agent code changes.

- **Problem**: Autonomous agents accumulate context quadratically, burning $50–$100 per multi-turn debugging session.
- **Solution**: A transparent proxy that reduces token consumption by 40–60% with zero agent modifications.
- **Constraint**: Code syntax must never be corrupted. Compression must be deterministic and offline.

## Architecture

```
Agent (ANTHROPIC_BASE_URL=http://localhost:8642)
  │
  ▼  port 8642
gateway-proxy (Go)
  │  payload > 16 000 bytes
  ▼
compactor-worker (Python/FastAPI)  ← internal Docker network only
  │  returns optimized payload
  ▼
gateway-proxy (Go) — appends API keys, forwards stream
  │
  ▼
Cloud LLM Provider (Anthropic / OpenAI / OpenRouter)
```

**Five-stage lifecycle**: Ingestion → Volumetric Gating → AST Protection & Pruning → Payload Sync → Streaming Delivery

**Stage 3 (Compression) has three ordered sub-phases**:
- **Phase A — Tool Result Compression**: truncate verbose terminal output, file dumps, stack traces
- **Phase B — Code Insulation (AST Guard)**: Tree-sitter-based protection of code blocks; structural tokens are immutable
- **Phase C — Text Distillation**: collapse whitespace, strip duplicate blank lines, normalize boilerplate

**Phase B always runs before Phase C** — never run text heuristics on already-identified code blocks.

## Validation Commands

After code, config, or feature changes, run the full validation pipeline:

```bash
# Full stack — lint, typecheck (go vet), unit tests, build, integration tests
cd gateway-proxy && go vet ./... && go test ./... -v && docker compose build
cd compactor-worker && python -m black --check app/ tests/ && python -m isort --check-only app/ tests/ && python -m pytest tests/unit/ -v && docker compose build
```

For documentation-only edits (markdown, docs/, AGENTS.md, CLAUDE.md), use content-scoped validation:

```bash
cd gateway-proxy && go vet ./...
cd compactor-worker && python -m black --check app/ tests/ && python -m isort --check-only app/ tests/
```

Skip `docker compose build` during drafting unless the change also touches code, config, dependencies, CI, or runtime behavior.

For temporary working files, use the workspace-local `tmp/` directory. Do not use the system `/tmp` path for this repository.

**MANDATORY FOR ALL AGENTS**: after making any code, configuration, CI, or feature change — run the full validation pipeline, fix every vet failure, test failure, lint failure, and Docker Compose build issue before finishing. For documentation-only edits, run content-scoped validation before finishing. This is required even when the issue was already present or was not introduced by the current change.

## Critical Rules

| Rule | Reason |
|------|--------|
| Gateway port **8642 only** in production | Worker port 8000 is internal sidecar only |
| **Fail open** on worker errors | Never block a request because compression failed |
| AST protection before text distillation | Code blocks must be identified before any text compression runs |
| Bypass < 16 000 bytes | Never add compression latency to short turns |
| **No API key logging** | Never log `x-api-key`, `Authorization`, or equivalent headers |
| Use `log/slog` in Go | Never `fmt.Println` or `log` package in hot path |
| Context propagation in Go | Every outbound HTTP call must receive `r.Context()`, never `context.Background()` |
| SSE fidelity | Flush each SSE chunk before reading the next; never buffer full stream |
| Pydantic for all Python schemas | Never accept raw `dict` at API boundaries |
| Config is live for worker | `config/decimator.yaml` changes need `docker compose restart` (no rebuild) |
| No SSRF | Upstream URLs are hardcoded constants, never derived from user input |

For temporary working files, use the workspace-local `tmp/` directory. Do not use the system `/tmp` path for this repository.

## Build & Run Commands

```bash
# Full stack (first run ~3–5 min)
docker compose up --build -d

# Rebuild a single service
docker compose build gateway-proxy && docker compose up -d gateway-proxy
docker compose build compactor-worker && docker compose up -d compactor-worker

# Restart worker (after config change — no rebuild needed)
docker compose restart compactor-worker

# Tail logs
docker compose logs -f gateway-proxy
docker compose logs -f compactor-worker

# Verify health
docker compose ps
curl -s http://localhost:8000/health          # worker
curl -s http://localhost:8642/health          # gateway

# Full stack teardown
docker compose down
docker compose down -v   # + wipe volumes
```

**MANDATORY after every code, config, or Dockerfile change**: `docker compose build <service>` must succeed with zero errors. Then verify `docker compose up -d` starts cleanly and `docker compose ps` shows both services running.

## Directory Layout

```
prompt-decimator/
├── docker-compose.yml
├── CLAUDE.md                          # You're reading this file
├── AGENTS.md                          # This file — synthesized reference
├── config/
│   └── decimator.yaml                 # Live config for worker (bind-mounted)
├── gateway-proxy/                     # Go 1.22, Alpine
│   ├── Dockerfile
│   ├── go.mod / go.sum
│   ├── main.go                        # HTTP server, handler wiring, size gating
│   └── handlers/
│       ├── proxy.go                   # Anthropic + OpenAI proxy handlers
│       └── router.go                  # Route registration
└── compactor-worker/                  # Python 3.11, FastAPI
    ├── Dockerfile
    ├── requirements.txt
    └── app/
        ├── main.py                    # FastAPI app, route registration
        ├── core/
        │   ├── compression.py        # Text heuristics, tool trace pruning
        │   └── ast_guard.py           # Tree-sitter AST code insulation
        └── schemas/
            └── payload.py             # Pydantic request/response models
```

## Ports

| Port | Service | Purpose |
|------|---------|---------|
| 8642 | `gateway-proxy` | AI API proxy — agents point here |
| 8000 | `compactor-worker` | Internal compression worker (Docker network only, not host-bound) |

## Go Standards (Key Points)

- Use `MixedCaps` naming. Never underscores in identifiers.
- Acronyms: `URL`, `SSE`, `HTTP` (exported); `url`, `sse` (unexported).
- Error strings: lowercase, no trailing punctuation. Wrap at every package boundary.
- Fail open pattern:
  ```go
  compressed, err := callWorker(r.Context(), workerURL, bodyBytes)
  if err != nil {
      slog.Warn("worker unreachable, using raw payload", "error", err)
      compressed = bodyBytes
  }
  ```
- Never use `panic` in hot path. `log.Fatalf` only at startup for unrecoverable config errors.
- Use `httputil.NewSingleHostReverseProxy` with a `Director` function. Set `outReq.Host` in the `Director`, not `r.Header["Host"]`.
- Multi-stage build: `golang:1.22-alpine` → `alpine:3.19`. Statically linked binary. No CGO.

## Python Standards (Key Points)

- **Black** formatting (line length 88), **isort** for import ordering.
- Type annotations on all function signatures. Use `from __future__ import annotations`.
- PEP 8 naming: `snake_case` modules/functions, `PascalCase` classes, `UPPER_SNAKE_CASE` constants.
- Every endpoint uses typed Pydantic models — never raw `dict` at boundaries.
- AST guard invariants:
  1. Extract all fenced code blocks (` ```lang ... ``` `) before any text heuristics.
  2. Structural tokens (brackets, semicolons, indentation, operators) identified by Tree-sitter must not be removed.
  3. On parse failure (unsupported language or syntax error), pass block through **unmodified**.
  4. Re-insert code blocks at original positions after text compression.
- Use `tree-sitter-python`, `tree-sitter-javascript`, `tree-sitter-typescript`, `tree-sitter-go` individually — **not** `tree-sitter-languages`.
- Log exceptions with `logging.exception` (includes traceback). Never bare `print`.
- Log only metadata (byte counts, ratios, message counts) — never message content from user payloads.

## Testing

```bash
# Go
cd gateway-proxy && go test ./... -v
cd gateway-proxy && go vet ./...

# Python
cd compactor-worker && python -m pytest -v
cd compactor-worker && python -m pytest tests/unit/ -v          # fast, no HTTP
cd compactor-worker && python -m pytest tests/integration/ -v   # FastAPI via TestClient
cd compactor-worker && python -m black --check app/ tests/
cd compactor-worker && python -m isort --check-only app/ tests/
```

**Critical**: No mocking of Tree-sitter in tests. Integration tests run real parser instances to verify compressed code blocks still parse correctly.

### Local CI verification with `act`

Before pushing, run the full GitHub Actions pipeline locally:

```bash
act -j test-go && act -j test-python && act -j docker-build
```

On Apple Silicon, use the full-size runner image for the Docker build job:

```bash
act -j docker-build -P ubuntu-latest=catthehacker/ubuntu:act-latest --container-architecture linux/amd64
```

Install: `brew install act` (macOS). See `docs/TESTS.md` for full usage.

## Config (`config/decimator.yaml`)

Key settings:
- `compression_profiles.max_uncompressed_tail_messages`: 3 newest messages are never compressed
- `rulesets.prune_tool_outputs.enabled`: enable/disable tool result pruning
- `rulesets.prune_tool_outputs.max_tool_char_limit`: 1000
- `rulesets.syntax_preserver.languages_enabled`: python, javascript, typescript, go

Gateway config (upstream URLs, ports, `BYPASS_THRESHOLD_BYTES`) is via environment variables in `docker-compose.yml`.

## What Not to Build

- No prompt caching management (that's the agent's job)
- No response mutation or content filtering
- No multi-tenant / SaaS features
- No ML-based compression (must be deterministic heuristics + AST only)
- No TLS termination on the proxy (agent handles outbound TLS)
- No GUI / admin dashboard
- No Windows-native binaries
- No metrics database (logs are discarded on container restart)
- No load balancing / retry logic

## Keeping Docs Updated

After significant changes, update the relevant doc:
- New Go packages or patterns → `docs/CODE-STANDARD.md`
- Architecture or network topology changes → `docs/ARCHITECTURE.md`
- New test patterns → `docs/TESTS.md`
- Goal or success criteria changes → `docs/GOALS.md`
