# Skill Forge

Semester project: an agent that writes, security-checks, sandboxes and hot-loads its own
MCP tools. See README.md for architecture and docs/DEMO_SCRIPT.md for the live demo.

## Commands

- Python is in `.venv` (3.11). Use `.venv/bin/python`, `.venv/bin/pytest`; there is no `python` on PATH.
- Tests: `sg docker -c ".venv/bin/pytest -q -m 'not integration'"` and `npm --prefix frontend test`. The two integration tests call Gemini and need GOOGLE_API_KEY.
- Anything that starts Docker must run through `sg docker -c "..."` (user's docker group isn't active in every shell).
- Backend: `sg docker -c ".venv/bin/uvicorn api.app:app --port 8000"`; frontend: `npm --prefix frontend run dev`. Never add `--reload`: forging a tool writes a .py file, which would restart the server in the middle of it.
- Offline mode (no internet / no Gemini quota): prefix the backend with `SKILL_FORGE_ARCHITECT=offline`. It uses the deterministic DryRunArchitect, which only knows the 20 cold-start tasks in `benchmarks/tasks.json`, and its own `qdrant_storage_offline/` memory.
- Benchmarks: `sg docker -c ".venv/bin/python -m benchmarks.eval_suite --mode dry-run"` (headline numbers) / `--mode live`. Figures: `.venv/bin/python scripts/make_figures.py`.
- Sandbox image: `sg docker -c "docker build -t skill-forge-sandbox:latest -f Dockerfile.sandbox ."`. Rebuild it after changing `Dockerfile.sandbox` or `constraints.txt` (the tested versions, used by the host and the image).
- Pre-demo check: `/demo-check`. After code changes: `/refresh-results`.

## Rules

- Never read, print or commit `.env` (real Google API key). A hook blocks it; edit `.env.example` instead.
- LLM is Google Gemini free tier (`gemini-3.5-flash-lite` attempt 1, `gemini-3.8-flash` retries; when one is unavailable, the other takes over). The user has no paid API credits - don't suggest paid APIs.
- Headline results are the dry-run numbers; `docs/LIVE_RUN_REPORT.md` and `docs/LIVE_RUN_2_REPORT.md` are saved records - don't edit them.
- `synthesized_tools/*.py` is generated output (gitignored). Tests use an in-memory registry (`SkillRegistry(":memory:")`, writes no files) or a temporary folder (`tools_dir=tmp_path`).
- Forged code never runs in the host process: tests, schema description and every call go through `docker_sandbox/runner.py`. Keep it that way.
- The embedding model is cached in `.cache/fastembed` (gitignored), not /tmp, so it survives reboots.
- Commit and push after each completed, tested stage. Explain things to the user in simple words.
