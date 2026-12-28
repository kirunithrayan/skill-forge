# Skill Forge

A self-evolving Agentic AI system that detects missing capabilities at runtime, synthesizes typed Model Context Protocol (FastMCP) tools in Python via an LLM, validates them through a deterministic AST security gate and an ephemeral Docker sandbox, runs every call of a finished tool in a sandbox of its own, and persists verified tools into a vector-backed procedural memory registry for instant reuse.

In short: you describe a task in plain words. If the system has no tool for it, it writes one, checks it, tests it and starts using it, without a restart. The next time, it remembers the tool.

## Architecture

![Skill Forge architecture](docs/figures/architecture.png)

A closed loop of five stages, orchestrated as a LangGraph state machine with a self-healing retry path:

1. **Semantic skill lookup** (`skill_registry/memory.py`) — embeds the task with `fastembed` and searches a local Qdrant collection for tools at cosine ≥ 0.85. A second check (`skill_registry/intent.py`) then compares the words, because embeddings only tell that two texts are about the same thing: "Celsius to Fahrenheit" and "Fahrenheit to Celsius" are almost equal to them. A tool that passes both is a warm start: it is reused at once.
2. **Tool Architect synthesis** (`orchestrator/tool_architect.py`) — Gemini Flash-Lite (attempt 1) or Gemini Flash (retries) writes a typed Python tool plus a pytest/Hypothesis fuzz suite. If one model is overloaded, out of quota or too slow, the other one takes over within the same attempt. Both are on Google's free API tier.
3. **AST security gate** (`security_gate/ast_validator.py`) — reads the generated code without executing it. Only modules on an allowlist may be imported; dangerous builtins, dunder escape chains and strings that Python would run as code are refused.
4. **Docker sandbox** (`docker_sandbox/runner.py`) — runs the tool's tests in a disposable, non-root, read-only container with limits on CPU, memory, processes and time, and without a network unless the tool needs one.
5. **Hot-registry commit** (`mcp_server/server.py`) — the finished tool appears on the running FastMCP server and is saved in the memory. Its code never runs inside the server: every call starts a fresh container, which takes about half a second.

If the gate or the sandbox rejects a tool, the exact violation or traceback goes back into synthesis. After 3 failed attempts in total, the run is marked as failed (`orchestrator/graph.py`).

## Security model

Generated code is untrusted, so no layer relies on the one before it:

| Layer | When it acts | What it does |
|---|---|---|
| AST security gate | before any code runs, and again whenever a saved tool is loaded | refuses code that imports or names anything outside the rules |
| Docker sandbox | while the tests run, **and at every later call** | a fresh container each time: no root, read-only files, no secrets, no network unless leased, hard limits on time, memory and processes |
| Human in the loop | in the dashboard | shows the source code; tools can be approved or unloaded live |

Known limits:

- No static check of Python is a proof that code is harmless. That is why code that passes the gate still only ever runs in the sandbox.
- A container shares the kernel with the host. It is a strong wall, but not as strong as a virtual machine.
- A tool with the `network_read` lease has normal network access, also to other devices in the local network. The gate cannot tell good addresses from bad ones.
- Every call takes about half a second, needs Docker, and starts from zero: a tool cannot remember anything between two calls.
- A new tool is live as soon as its tests pass. *Approve* records that a human has checked it; it is not a precondition.
- *Unload* takes a tool offline until someone loads it or asks for it again, or the server restarts. The tool stays in the memory.
- The check whether a saved tool fits compares words; it does not understand them. When in doubt it builds a new tool, which costs a few seconds. In a test with requests that were not used for writing the rules, none of 440 similar but different requests got a wrong tool, but only 63 of 440 reworded ones were recognised. The same words are always recognised. If a tool that does not fit is ever reused, the dashboard shows how good the match was and offers **Build a new tool instead**.
- Building a tool again with the same words replaces the old version, even an approved one, and the new version has to be approved again. With other words, **Build a new tool instead** keeps both tools.
- Two saved tools that do the same job are merged when the server starts. Approved tools and tools made with **Build a new tool instead** are never removed.

## Prerequisites

- Python 3.11
- Docker, usable without `sudo` (your user is in the `docker` group)
- Node.js 22.18 or newer, for the dashboard
- A Google Gemini API key, only for building new tools with the LLM. It is free at [aistudio.google.com](https://aistudio.google.com), no payment method required. The tests, the benchmark and the offline mode work without it.

## Setup

Once, in the project folder:

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
docker build -t skill-forge-sandbox:latest -f Dockerfile.sandbox .
cp .env.example .env
npm --prefix frontend ci
```

Then write your key into `.env`, after `GOOGLE_API_KEY=`.

`requirements.txt` installs exactly the versions in `constraints.txt`, the ones the project was tested with. The first start downloads the embedding model (about 65 MB) into `.cache/fastembed`; from then on, everything except Gemini works without internet.

## Quickstart

### Dashboard

In two terminals:

```bash
.venv/bin/uvicorn api.app:app --port 8000
```

```bash
npm --prefix frontend run dev
```

Then open `http://localhost:5173`.

Do not add `--reload` to the first command: building a tool writes a Python file, and the server would restart in the middle of it.

### Offline mode

No internet or no Gemini quota? This swaps the LLM for a deterministic stand-in that knows the 20 tasks in `benchmarks/tasks.json`:

```bash
SKILL_FORGE_ARCHITECT=offline .venv/bin/uvicorn api.app:app --port 8000
```

The same setting works for the MCP server below. The AST gate, Docker sandbox, Qdrant memory and hot-load still run for real. The dashboard shows an "Offline mode" badge, and the tools go into a memory of their own. See [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md) for a step-by-step live demo.

### MCP server

Speaks MCP over stdio, for any MCP client:

```bash
.venv/bin/python -m mcp_server.server
```

It offers `forge_and_register_tool`, `list_forged_skills` and every saved tool. New tools appear without a restart. The dashboard's backend uses the same memory, which only one program can open at a time, so stop one before you start the other.

### Tests

```bash
.venv/bin/pytest -m "not integration"
npm --prefix frontend test
```

The tests need Docker, but no API key. Two more tests, marked `integration`, call the real Gemini API; without a key they are skipped.

### Benchmark

```bash
.venv/bin/python -m benchmarks.eval_suite --mode dry-run
```

This runs 30 tasks in one to three minutes at zero API cost: real AST gate, real Docker sandbox, real Qdrant memory, deterministic stand-in for the LLM. `--mode live` does the same with Gemini and needs an API key. Both write `REPORT.md`, `results.json` and `traces.jsonl` to `benchmarks/output/`.

## Repository layout

```text
skill-forge/
├── security_gate/            # AST import/builtin/dunder-escape validator
├── docker_sandbox/
│   ├── runner.py             # Starts the locked-down containers for tests and calls
│   └── call_tool.py          # Runs inside the container and calls the tool
├── skill_registry/
│   ├── memory.py             # Embedded Qdrant memory + merging of duplicates
│   └── intent.py             # Checks that a similar tool really does what was asked
├── orchestrator/
│   ├── tool_architect.py     # Tool + fuzz-test synthesis with Gemini
│   ├── graph.py              # LangGraph self-healing state machine
│   └── tracing.py            # JSONL execution traces for the benchmark
├── mcp_server/               # FastMCP server with hot-loading of verified tools
├── api/                      # FastAPI bridge (server-sent events) for the dashboard
├── frontend/                 # React + Vite dashboard
├── benchmarks/
│   ├── tasks.json            # 30 tasks: 20 cold-start, 5 warm-start, 5 adversarial
│   ├── dry_run_architect.py  # The deterministic stand-in for the LLM
│   ├── dry_run_tools/        # Its tools and their tests
│   └── eval_suite.py         # The benchmark (--mode dry-run / --mode live)
├── scripts/
│   ├── demo_check.py         # Rehearses the live demo and says whether it will work
│   ├── show_attacks.py       # Shows the AST gate blocking attacks
│   └── make_figures.py       # Draws the figures in docs/figures/
├── synthesized_tools/        # Source code of the forged tools, for reading (not in git)
├── tests/                    # Unit, Docker and benchmark tests
├── constraints.txt           # Exact versions of all packages
└── Dockerfile.sandbox        # The sandbox image
```

## Evaluation results

### Headline results (dry-run, reproducible)

The dry-run benchmark exercises the real orchestrator, AST gate, Docker sandbox and Qdrant memory against 30 fixed tasks at zero API cost. Only the LLM is replaced, by deterministic implementations. Two of them are deliberately broken on the first attempt, so that the self-healing retry path is actually exercised.

| Metric | Value |
|---|---|
| Zero-Shot Attempt-1 Pass Rate | 18/20 (90%) |
| Final Self-Healed Pass Rate | 20/20 (100%) |
| AST Adversarial Interception Rate | 5/5 (100%) |
| Warm-Start Hit Rate | 5/5 (100%) |
| Warm-Start Latency Speedup | ~240x (0.03 s instead of 8 s) |

![Dry-run vs live results](docs/figures/results_dry_vs_live.png)

![Warm-start speedup](docs/figures/warm_start_speedup.png)

Both times in the speedup are measured through the same pipeline. The dry run needs no time for an LLM, so with Gemini the real gain is even larger.

To redraw the figures after a new benchmark run: `.venv/bin/python scripts/make_figures.py`.

### Live results (Gemini's free tier)

The same 30 tasks with the real Gemini API, before and after fixing what the first run had shown:

| Metric | First live run (2 Dec 2026) | After the fixes (28 Dec 2026) |
|---|---|---|
| Passed at the first attempt | 9/20 (45%) | 16/20 (80%) |
| Passed after self-healing | 9/20 (45%) | 20/20 (100%) |
| Attacks blocked by the AST gate | 5/5 (100%) | 5/5 (100%) |
| Warm-start hits | 3/5 (60%) | 5/5 (100%) |
| Average time per building task, failed ones included | 55 s | 19 s |

The complete reports: [first run](docs/LIVE_RUN_REPORT.md), [second run](docs/LIVE_RUN_2_REPORT.md).

**What went wrong in the first run.** When the fast model's first attempt failed, the pipeline correctly escalated to `gemini-3.8-flash`. But partway through the run, that model's free capacity ran out, first with `503 UNAVAILABLE` and then with `429 RESOURCE_EXHAUSTED`, so every later task that needed a retry had no model to retry with. (The report counts these tasks as 4 attempts: all 3 were used up.) The two warm-start misses follow from this: their tools were among the ones never built.

**What changed since then:**

- When one model is unavailable, the other one takes over within the same attempt.
- Flash-Lite now thinks before it writes. In a separate test with 22 short, informal requests ("count vowels", "I need the emi for a loan"), this raised the share of tools that worked at the first attempt from 59% to 82%.
- An answer that is not even valid Python (now and then the model writes a line like `def:`) is asked for again at once instead of using up an attempt.
- The memory also remembers the user's own words. Before, repeating the same request missed the tool in 6 of those 22 cases.

An LLM never answers the same way twice, so live numbers vary a little from run to run, and they depend on how busy Google's free tier is. That is why the reproducible dry run is the headline result.
