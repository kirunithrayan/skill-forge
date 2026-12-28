---
name: refresh-results
description: Re-run the dry-run benchmark, regenerate the presentation figures, and make sure the README results table matches the new numbers.
disable-model-invocation: true
---

# Refresh results

Keep the benchmark numbers, figures and README in sync after code changes.

1. Run the dry-run benchmark (about a minute; needs Docker, no API key):
   ```bash
   sg docker -c ".venv/bin/python -m benchmarks.eval_suite --mode dry-run"
   ```
2. Read `benchmarks/output/REPORT.md`. Every cold-start task must have succeeded, only `cold_01`
   and `cold_04` with 2 attempts. If not, stop and tell the user: something is broken.
3. Regenerate the figures: `.venv/bin/python scripts/make_figures.py`, then open each PNG
   in `docs/figures/` and check for overlapping labels.
4. Compare the "Headline results" table in `README.md` with REPORT.md. The warm-start speedup
   depends on how busy the computer is, so it is only given roughly; change it if it is off by
   more than a third. Update the README only where a number changed.
5. Do NOT touch the saved records of past live runs, `docs/LIVE_RUN*.md`.
6. Tell the user which numbers changed (old -> new), if any, and ask before committing.
