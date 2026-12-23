# CLAUDE.md

System architecture, components, and data flow: @docs/ARCHITECTURE.md
Project goals, success criteria, and non-goals: @docs/GOALS.md
Go and Python code standards, naming, error handling, logging: @docs/CODE-STANDARD.md
Testing strategy, commands, and patterns: @docs/TESTS.md

## Commands

```bash
# Build and start the full stack (first run ~3–5 min for Go compile + Python deps)
docker compose up --build -d

# Tail logs
docker compose logs -f gateway-proxy
docker compose logs -f compactor-worker

# Verify stack health
docker compose ps
curl -s http://localhost:8000/health          # → {"status":"ok"} (worker, internal)

# Test Anthropic proxy path (replace with a real key)
curl -s http://localhost:8642/v1/messages \
  -H "x-api-key: $ANTHROPIC_API_KEY" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{"model":"claude-haiku-4-5","max_tokens":10,"messages":[{"role":"user","content":"Say: ok"}]}'

# Rebuild gateway only (no worker restart)
docker compose build gateway-proxy && docker compose up -d gateway-proxy

# Rebuild worker only
docker compose build compactor-worker && docker compose up -d compactor-worker

# Stop everything / wipe state
docker compose down
docker compose down -v

# ── Local Python development (compactor-worker) ──────────────────────────────

# Install / sync all deps including dev group into .venv (run after git pull too)
cd compactor-worker && uv sync

# Run the worker locally with hot-reload (does NOT use Docker)
cd compactor-worker && uv run uvicorn app.main:app --reload --port 8000

# Run tests
cd compactor-worker && uv run pytest tests/ -v

# Format and lint
cd compactor-worker && uv run black app/ tests/
cd compactor-worker && uv run isort app/ tests/
cd compactor-worker && uv run black --check app/ tests/

# Add a production dependency (updates pyproject.toml + uv.lock)
cd compactor-worker && uv add some-package

# Add a dev-only dependency
cd compactor-worker && uv add --dev some-package

# Update all deps to latest allowed versions and regenerate uv.lock
cd compactor-worker && uv lock --upgrade
```

After any code change: `docker compose build <service>` must succeed with zero errors before finishing.

MANDATORY FOR ALL AGENTS: after every code, config, or Dockerfile change — rebuild with `docker compose build`, verify `docker compose up -d` starts cleanly, and confirm both services are running with `docker compose ps`. Fix every build failure and runtime error before finishing.

## Critical rules

- **Gateway port 8642 only** — NEVER bind worker port 8000 externally in production; the worker is an internal sidecar only accessible within the Docker Compose network
- **Fail open on worker errors** — if the compactor-worker is unreachable, the Go gateway MUST fall back to the raw payload and forward it unmodified; never block a request because compression failed
- **AST protection runs before text distillation** — Phase B (code insulation) must complete before Phase C (text compression); never run text heuristics on already-identified code blocks
- **Bypass threshold** — payloads under 16 000 bytes (~4 K tokens) skip the worker entirely and flush directly downstream; never add compression latency to short turns
- **No API key logging** — values from `x-api-key`, `Authorization`, and equivalent headers must never appear in any log line in either service
- **slog everywhere in Go** — use `log/slog` for all structured logging; never use `fmt.Println` or the `log` package for operational messages (`log.Fatalf` at startup is the only exception)
- **Context propagation** — every outbound HTTP call from the Go gateway must receive `r.Context()`; never use `context.Background()` in the hot path
- **SSE fidelity** — the gateway must flush each SSE chunk to the client before processing the next one; never buffer a full stream before writing
- **uv only — no bare pip** — all Python dependency operations use `uv add`, `uv sync`, or `uv run`; never run `pip install` directly anywhere in this project (local, Docker, CI)
- **Pydantic for all schemas** — every compactor-worker endpoint must validate request and response bodies with Pydantic models; never accept raw dicts at API boundaries
- **Config is live** — `config/decimator.yaml` is bind-mounted; changing it requires `docker compose restart` (no rebuild) for the worker, but gateway reads config at startup and requires a rebuild
- **No SSRF** — upstream target URLs (`api.anthropic.com`, `api.openai.com`) are hardcoded constants in the Go gateway, never derived from user-supplied request headers

## Architecture summary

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

Five-stage lifecycle per request: **Ingestion → Volumetric Gating → AST Protection & Pruning → Payload Sync → Streaming Delivery**

Full diagram and stage specifications: @docs/ARCHITECTURE.md

## Ports

| Port | Service | Purpose |
|------|---------|---------|
| 8642 | gateway-proxy | AI API proxy — point agents here |
| 8000 | compactor-worker | Internal compression worker (Docker network only) |

## Config

`config/decimator.yaml` controls compression profiles, tool pruning, and AST language support. It is bind-mounted at `/app/config/decimator.yaml` inside the worker container. To apply changes to the worker:

```bash
docker compose restart compactor-worker   # reload config — no rebuild needed
```

Gateway configuration (upstream URLs, ports, bypass threshold via `BYPASS_THRESHOLD_BYTES`) is set via environment variables in `docker-compose.yml`.

## Keeping docs updated

After completing significant changes, update the relevant doc files:
- New Go packages or patterns → `docs/CODE-STANDARD.md`
- Architecture changes → `docs/ARCHITECTURE.md`
- New test patterns → `docs/TESTS.md`
- Goal changes → `docs/GOALS.md`
