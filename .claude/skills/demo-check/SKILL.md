---
name: demo-check
description: Pre-exam smoke test of the live dashboard demo - starts the offline backend, runs the three demo-script forges (cold start, self-healing, warm start), reports pass/fail, then resets the offline memory so the real demo starts clean.
disable-model-invocation: true
---

# Demo check

Verify the live demo in `docs/DEMO_SCRIPT.md` will work, without needing internet.

1. Make sure nothing is already on port 8000 (`curl -s -m 3 localhost:8000/api/health`).
   If something is, ask the user before stopping it.
2. Start a clean offline backend in the background:
   ```bash
   rm -rf qdrant_storage_offline
   sg docker -c "SKILL_FORGE_ARCHITECT=offline .venv/bin/uvicorn api.app:app --host 127.0.0.1 --port 8000"
   ```
   Wait until `/api/health` answers (use an until-loop, not sleep).
3. Run `.venv/bin/python scripts/demo_check.py` and show its PASS/FAIL lines.
4. If `$ARGUMENTS` contains `live`, also tell the user to restart the backend in live
   mode and run the script again; a live run needs Wi-Fi and Gemini quota.
5. Clean up: stop the backend, `rm -rf qdrant_storage_offline`, and delete the files the
   run created in `synthesized_tools/` (`int_to_roman.py`, `parse_iso8601_duration.py`)
   only if `git status` shows them as untracked.
6. Report in plain words: READY or NOT READY, and for any FAIL the likely cause
   (Docker not running, `sg docker` permission, port busy) from the "If something goes
   wrong" table in `docs/DEMO_SCRIPT.md`.
