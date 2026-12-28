---
name: demo-check
description: Pre-exam check of the live demo - rehearses every step of docs/DEMO_SCRIPT.md in a temporary memory and reports READY or NOT READY in plain words.
disable-model-invocation: true
---

# Demo check

1. Run the rehearsal (about 10 seconds, no internet needed):
   ```bash
   sg docker -c ".venv/bin/python scripts/demo_check.py"
   ```
   It uses the real gate, sandbox and memory code, but a temporary memory of its own. So
   nothing has to be started before it and nothing has to be cleaned up afterwards.
2. If `$ARGUMENTS` contains `live`, run it again with `--live` (real Gemini; needs Wi-Fi and
   some free quota).
3. If it reports that the running backend's memory already contains tools, tell the user which
   ones, and point to "Empty the memory" in `docs/DEMO_SCRIPT.md`. Do not delete them yourself.
4. Report in plain words: READY or NOT READY. For every FAIL, give the likely cause and the fix
   from the table "If something goes wrong" in `docs/DEMO_SCRIPT.md`.
