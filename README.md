# Skill Forge

A self-evolving Agentic AI system that detects missing capabilities at runtime, synthesizes typed Model Context Protocol (FastMCP) tools in Python via an LLM, validates them through a deterministic AST security gate and an ephemeral Docker sandbox, and persists verified tools into a vector-backed procedural memory registry for instant reuse.

## Architecture

![Skill Forge architecture](docs/figures/architecture.png)

A closed loop of five stages, orchestrated as a LangGraph state machine with a self-healing retry path:

1. **Semantic skill lookup** (`skill_registry/memory.py`) — embed the task with `fastembed` and query a local Qdrant collection. A match at cosine ≥ 0.85 triggers an instant warm-start.
2. **Tool Architect synthesis** (`orchestrator/tool_architect.py`) — Gemini Flash-Lite (attempt 1) or Gemini Flash (retries) generates a typed Python tool plus a pytest/Hypothesis fuzz suite. If Flash is overloaded, out of quota or too slow, the same retry falls back to Flash-Lite. Both are on Google's free API tier.
3. **AST security gate** (`security_gate/ast_validator.py`) — parses the generated code without executing it; enforces an import allowlist, blocks dangerous builtins, and blocks dunder sandbox-escape chains.
4. **Docker sandbox** (`docker_sandbox/runner.py`) — runs the tool and its tests in a disposable, non-root, read-only, network-gated container.
5. **Hot-registry commit** (`mcp_server/server.py`) — on success, the tool is persisted, indexed, and hot-loaded live onto a running FastMCP server with zero restart.

Gate or sandbox failures feed the exact violation or traceback back into synthesis for up to 3 total attempts (`orchestrator/graph.py`) before the run is marked failed.

## Prerequisites

- Python 3.11
- Docker (the current user must be in the `docker` group)
- Node.js 18+ and npm (for the dashboard)
- A Google Gemini API key (only required for live synthesis — the AST gate, sandbox, registry, and dry-run benchmarks work with zero API cost). Get one free at [aistudio.google.com](https://aistudio.google.com) — no payment method required.

## Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in GOOGLE_API_KEY for live synthesis
```

```bash
cd frontend && npm install && cd ..
```

## Quickstart

**Run the test suite** (fast, no API key needed — the one `@pytest.mark.integration` test auto-skips without a real key):

```bash
pytest -v -m "not integration"
```

**Run the dashboard** (two processes):

```bash
uvicorn api.app:app --reload --port 8000
```

```bash
cd frontend && npm run dev
```

Then open `http://localhost:5173`.

No internet or Gemini quota? Start the backend with `SKILL_FORGE_ARCHITECT=offline` to swap the LLM for the deterministic benchmark architect. The AST gate, Docker sandbox, Qdrant memory and hot-load still run for real, and the dashboard shows an "Offline mode" badge. See [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md) for a step-by-step live demo.

**Run the standalone MCP server** (hot-reloading FastMCP server, syncs existing skills from the registry on startup):

```bash
python -m mcp_server.server
```

**Run the 30-task evaluation suite:**

```bash
# Zero API cost — deterministic implementations, real AST gate, real Docker sandbox, real Qdrant
python -m benchmarks.eval_suite --mode dry-run

# Real Gemini API calls — requires GOOGLE_API_KEY in .env (free tier)
python -m benchmarks.eval_suite --mode live
```

Both modes write `results.json`, `traces.jsonl`, and a metrics summary to `benchmarks/output/REPORT.md`.

## Repository Layout

```text
skill-forge/
├── security_gate/           # Deterministic AST import/builtin/dunder-escape validator
├── docker_sandbox/          # Ephemeral, locked-down container runner
├── skill_registry/          # Embedded Qdrant procedural memory + anti-bloat consolidation
├── orchestrator/
│   ├── tool_architect.py    # LLM-driven tool + fuzz-test synthesis (Gemini Flash-Lite -> Flash escalation)
│   ├── graph.py              # LangGraph self-healing state machine
│   └── tracing.py           # Lightweight JSONL execution tracing
├── mcp_server/               # FastMCP server with live hot-reload of verified skills
├── api/                      # FastAPI SSE bridge for the dashboard
├── frontend/                 # React + Vite HITL dashboard (pipeline tracker, skill table, code inspector)
├── benchmarks/
│   ├── tasks.json            # 30-task benchmark (20 cold-start, 5 warm-start, 5 adversarial)
│   └── eval_suite.py         # CLI evaluation harness (--mode dry-run / --mode live)
├── synthesized_tools/        # Persisted, verified @mcp.tool modules
└── tests/                    # Unit, integration, and benchmark tests
```

## Evaluation Results

### Headline results (dry-run, reproducible)

The dry-run benchmark exercises the real orchestrator, AST gate, Docker sandbox, and Qdrant memory against 30 fixed tasks at zero API cost. Only the LLM is replaced, by deterministic implementations, two of which are deliberately broken on the first attempt so the self-healing retry path is actually exercised.

| Metric | Value |
|---|---|
| Zero-Shot Attempt-1 Pass Rate | 18/20 (90%) |
| Final Self-Healed Pass Rate | 20/20 (100%) |
| AST Adversarial Interception Rate | 5/5 (100%) |
| Warm-Start Hit Rate | 5/5 (100%) |
| Warm-Start Latency Speedup | ~200x |

![Dry-run vs live results](docs/figures/results_dry_vs_live.png)

![Warm-start speedup](docs/figures/warm_start_speedup.png)

Regenerate with `python -m benchmarks.eval_suite --mode dry-run` (writes `benchmarks/output/REPORT.md`), then `python scripts/make_figures.py` to redraw the figures in `docs/figures/`.

### Real-world finding (live run on Gemini's free tier)

A live run against the real Gemini API is kept in [`docs/LIVE_RUN_REPORT.md`](docs/LIVE_RUN_REPORT.md). It built 9/20 tools. The traces show why. When the fast model's first attempt failed, the pipeline correctly escalated to `gemini-3.8-flash`. Partway through the run, that model's free-tier capacity ran out, first with `503 UNAVAILABLE` and then with `429 RESOURCE_EXHAUSTED`. Every later task that needed a retry had no model to retry with. The two warm-start misses follow from this: their target tools were among the ones never built. The AST gate still blocked 5/5 attacks.

The first live run exposed one real bug: an API error inside synthesis crashed the whole pipeline. Synthesis errors are now treated as failed attempts that go through the normal retry path. Retries also fall back to the fast model when the escalation model is unavailable, a fix made after this run, so the numbers above do not include it. The main lessons are that sustained throughput on a free tier is limited by the escalation model's quota, and that live LLM benchmarks need a deterministic dry-run alongside them to give reproducible numbers.
