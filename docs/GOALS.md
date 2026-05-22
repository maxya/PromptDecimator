# Goals — PromptDecimator

## Problem Statement

Autonomous coding agents (Claude Code, Cursor CLI, Aider, OpenClaw) accumulate context quadratically. On every conversational turn, the agent resends the entire historical thread, full file tree listings, file read buffers, compilation traces, and tool definitions back to the LLM to preserve state:

```
Turn 1:  [System] + [Query]                                           =   4 000 tokens
Turn 2:  [System] + [Query 1] + [Tool Exec 1] + [Query 2]            =  12 000 tokens
Turn 3:  [System] + [Query 1] + [Tool Exec 1] + [Query 2] + ...      =  32 000 tokens
Turn 10: Context exceeds 140 000+ tokens. Cost per turn: $1.50–$3.00
```

A single 15-turn debugging session can burn $50–$100 in API credits. Beyond cost, massive prefill payloads cause:
- **TTFT slowdowns** — 120 K-token prefill stalls time-to-first-token by up to 30 seconds per turn.
- **"Lost in the Middle" degradation** — key semantic constraints buried deep in bloated context are frequently missed or ignored by the model.

Existing mitigations all have structural flaws:

| Tool | Structural Defect |
|------|------------------|
| Microsoft LLMLingua-2 | Trained on text perplexity; strips code brackets, semicolons, and array keys, corrupting syntax |
| Compresr-ai (YC-backed, 2026) | Client binary is open-source, but compression runs on their cloud — data leaves the developer's machine |
| Mem0 / Hermes Engine | Requires modifying agent core logic; cannot intercept compiled IDE binaries like Cursor |

## Primary Goal

Provide a **network-transparent context compression proxy** that reduces token consumption in multi-turn agent sessions by 40–60%, with zero changes to agent application code and zero data leaving the developer's local infrastructure.

## Success Criteria

A deployment is successful when all of the following hold:

1. **Proxy transparency** — Any AI agent that works with `ANTHROPIC_BASE_URL=https://api.anthropic.com` works identically with `ANTHROPIC_BASE_URL=http://localhost:8642`, with the only observable difference being a reduction in upstream token counts.
2. **Syntax integrity** — Code blocks in any compressed payload must parse without errors under the same language parser used for compression. No structural token (bracket, semicolon, indentation, array key) is ever removed from a code block.
3. **Compression ratio** — Large multi-turn payloads (> 16 000 bytes) achieve ≥ 40% token reduction on average in agent-realistic workloads without syntax corruption.
4. **Latency budget** — The worker round-trip adds ≤ 200 ms of latency for a 100 K-byte payload on commodity hardware (M1 Mac / equivalent cloud instance). Short payloads (≤ 16 000 bytes) add zero latency (bypass path).
5. **Fail-open guarantee** — If the compactor-worker is unreachable for any reason, the gateway forwards the original unmodified payload. The agent never receives an error caused by the proxy's internal state.
6. **Build reproducibility** — `docker compose up --build` on a clean machine with internet access produces a running, operational stack in one command with no manual steps.

## Non-Goals

These are intentionally out of scope. Do not implement them.

- **Automatic prompt caching** — PromptDecimator reduces payload size; it does not manage Anthropic/OpenAI prompt cache headers or cache breakpoints. That is the agent's responsibility.
- **Response mutation** — the proxy never modifies upstream provider responses. No content filtering, no summarization of model output, no injection into responses.
- **Multi-tenant / SaaS** — PromptDecimator is a single-developer local tool. No authentication layer, no per-user isolation, no billing.
- **ML-based compression** — no neural network inference runs in the compression path. All compression is deterministic heuristics + AST analysis. This is intentional: determinism, zero GPU requirements, and no model-weight licensing.
- **TLS termination** — the proxy listens on plain HTTP inside Docker; TLS is handled by the agent's outbound connection to `https://api.anthropic.com` (via the proxy's outbound connection, not its listen port).
- **GUI / web dashboard** — there is no admin UI in the initial release. Observability is via `docker compose logs`.
- **Windows native** — Docker Desktop on Windows is supported. Native Windows binaries are not a target.
- **Long-term metrics persistence** — no database, no analytics. Compression stats are logged per-request and discarded on container restart.
- **Load balancing / failover** — single upstream per provider. No retry logic.

## Design Principles

**Transparency over features.** The proxy must be invisible to agents during normal operation. Any behavior an agent cannot reproduce by calling the provider directly is a defect, except for the deliberate reduction in payload size.

**Determinism.** The same input payload must always produce the same output payload. No randomness. No LLM calls. No external state. This makes the compression behavior auditable and testable.

**Fail open on infrastructure errors.** If the worker is down, the gateway must forward raw payloads. The developer may pay more than expected, but they are never blocked. Circuit breakers and error escalation belong in the agent layer, not here.

**Code safety is non-negotiable.** A compression proxy that corrupts code syntax is worse than no proxy. The AST guard is not optional and cannot be disabled by config.

**Small surface area.** The gateway only examines `Content-Length`/body byte length and the HTTP path. The worker only touches `messages` content. Neither service examines or logs API key values.

## Target Users

- Developers running Claude Code, Aider, or Cursor in long, iterative sessions
- Engineers building multi-agent pipelines (LangGraph, CrewAI, AutoGen, n8n) that maintain large multi-turn histories
- Teams running AI-powered background workers in Docker Compose stacks
- Self-hosted infrastructure operators who cannot use cloud-side compression services due to data residency requirements
- Anyone paying $50+ per day in API bills from agent context accumulation

## Open-Source Positioning

PromptDecimator is positioned as a zero-dependency Docker Compose drop-in for the self-hosted infrastructure market. The entire integration is:
- One `docker compose up --build -d` command
- One environment variable change on the agent (`ANTHROPIC_BASE_URL` or `OPENAI_BASE_URL`)
- One YAML file to configure

No SDK installation, no API wrappers, no language runtime on the host. The open-source core drives adoption; the upsell path is fine-tuned compliance-preserving models and enterprise analytics dashboards.
