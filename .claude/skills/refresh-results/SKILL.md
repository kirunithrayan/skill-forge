---
name: refresh-results
description: Re-run the dry-run benchmark, regenerate the presentation figures, and make sure the README results table matches the new numbers.
disable-model-invocation: true
---

# Refresh results

Keep the benchmark numbers, figures and README in sync after code changes.

1. Run the dry-run benchmark (needs Docker, no API key; run in the background, it takes a few minutes):
   ```bash
   sg docker -c ".venv/bin/python -m benchmarks.eval_suite --mode dry-run"
   ```
2. Read `benchmarks/output/REPORT.md`.
3. Regenerate the figures: `.venv/bin/python scripts/make_figures.py`, then open each PNG
   in `docs/figures/` and check for overlapping labels.
4. Compare the "Headline results" table in `README.md` with REPORT.md (pass rates and the
   warm-start speedup, rounded). Update the README only where a number changed.
5. Do NOT touch `docs/LIVE_RUN_REPORT.md`; it is a saved record of a past live run.
6. Tell the user which numbers changed (old -> new), if any, and ask before committing.
