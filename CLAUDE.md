# Skill Forge

Semester project: an agent that writes, security-checks, sandboxes and hot-loads its own
MCP tools. See README.md for architecture and docs/DEMO_SCRIPT.md for the live demo.

## Commands

- Python is in `.venv` (3.11). Use `.venv/bin/python`, `.venv/bin/pytest`; there is no `python` on PATH.
- Tests: `.venv/bin/pytest -q -m "not integration"` (integration test needs GOOGLE_API_KEY).
- Anything that starts Docker must run through `sg docker -c "..."` (user's docker group isn't active in every shell).
- Backend: `sg docker -c ".venv/bin/uvicorn api.app:app --port 8000"`; frontend: `cd frontend && npm run dev`.
- Offline mode (no internet / no Gemini quota): prefix the backend with `SKILL_FORGE_ARCHITECT=offline`. It uses the deterministic DryRunArchitect, which only knows the exact task descriptions in `benchmarks/tasks.json`, and its own `qdrant_storage_offline/` memory.
- Benchmarks: `python -m benchmarks.eval_suite --mode dry-run` (headline numbers) / `--mode live`. Figures: `python scripts/make_figures.py`.
- Pre-demo check: `/demo-check`. After code changes: `/refresh-results`.

## Rules

- Never read, print or commit `.env` (real Google API key). A hook blocks it; edit `.env.example` instead.
- LLM is Google Gemini free tier (`gemini-3.5-flash-lite` attempt 1, `gemini-3.8-flash` retries, falling back to flash-lite when it is unavailable). The user has no paid API credits - don't suggest paid APIs.
- Headline results are the dry-run numbers; `docs/LIVE_RUN_REPORT.md` is a saved record - don't edit it.
- Files written to `synthesized_tools/` by test runs are generated output; delete them if untracked after testing.
- The embedding model is cached in `.cache/fastembed` (gitignored), not /tmp, so it survives reboots.
- Commit and push after each completed, tested stage. Explain things to the user in simple words.
