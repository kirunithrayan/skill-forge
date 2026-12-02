# Skill Forge

A self-evolving Agentic AI system that detects missing capabilities at runtime, synthesizes typed Model Context Protocol (FastMCP) tools in Python via an LLM, validates them through a deterministic AST security gate and an ephemeral Docker sandbox, and persists verified tools into a vector-backed procedural memory registry for instant reuse.

## Architecture

A closed loop of five stages, orchestrated as a LangGraph state machine with a self-healing retry path:

1. **Semantic skill lookup** (`skill_registry/memory.py`) — embed the task with `fastembed` and query a local Qdrant collection. A match at cosine ≥ 0.85 triggers an instant warm-start.
2. **Tool Architect synthesis** (`orchestrator/tool_architect.py`) — Gemini Flash-Lite (attempt 1) or Gemini Flash (retries) generates a typed Python tool plus a pytest/Hypothesis fuzz suite. Both are on Google's free API tier.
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

The dry-run benchmark exercises the real orchestrator, AST gate, Docker sandbox, and Qdrant memory against 30 fixed tasks at zero API cost, including two deliberately broken first attempts to verify the self-healing retry path actually heals rather than just existing in theory. See `benchmarks/output/REPORT.md` after running `python -m benchmarks.eval_suite --mode dry-run` for the current numbers — a recent run measured a 100% self-healed pass rate, 100% AST adversarial interception rate, and a ~199x warm-start latency speedup over cold-start synthesis.
