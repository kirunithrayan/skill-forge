# Live Demo Script (for evaluators)

About 5 minutes. Everything happens in the dashboard at `http://localhost:5173`.

## 0. Before the evaluators arrive (10 min early)

Open two terminals in the project folder.

**Terminal 1 — backend.** Pick ONE:

```bash
# Live mode: real Gemini. Needs Wi-Fi and free-tier quota.
source .venv/bin/activate
sg docker -c "uvicorn api.app:app --port 8000"
```

```bash
# Offline mode (backup): no internet needed. Gemini is replaced by the
# deterministic architect; AST gate, Docker sandbox, Qdrant, hot-load all run for real.
source .venv/bin/activate
rm -rf qdrant_storage_offline   # start with an empty memory
sg docker -c "SKILL_FORGE_ARCHITECT=offline uvicorn api.app:app --port 8000"
```

**Terminal 2 — dashboard:**

```bash
cd frontend && npm run dev
```

Open `http://localhost:5173`. The badge next to the title says which mode is running.

In live mode a retry can pause for about 25 seconds: if Google's bigger model is
overloaded, the system waits, then switches to the fast model. That is normal.

**Decide live vs offline:** do one practice forge in live mode. If it fails or takes
over a minute (bad Wi-Fi or quota used up), restart Terminal 1 in offline mode.
Be honest with the evaluators about which mode you are showing — the badge makes that clear.

## 1. Cold start — the system builds a brand-new tool

Paste into the box and click **Forge Tool**:

> Converts an integer between 1 and 3999 into its Roman numeral string representation.

Say: *"The system has no tool for this. Watch: it searches memory (miss), the LLM
writes the code and tests, the AST gate checks it without running it, the Docker
sandbox runs the tests, and the tool is registered and hot-loaded."*

Click the new tool in **Skill Registry** → show its code in **Code Inspector**.

## 2. Self-healing — the first attempt fails and the system fixes itself

> Parses an ISO-8601 duration string (e.g. 'P3DT4H5M') and returns the total number of seconds it represents.

Say: *"The first attempt imports a module that isn't allowed. The AST gate blocks
it and sends the exact error back to the LLM. Attempt 2 fixes it and passes."*

(Offline mode always fails attempt 1 here on purpose. In live mode it may pass first try.)

## 3. Warm start — reusing memory, about 200× faster

Paste a *differently worded* version of task 1:

> Convert a whole number between 1 and 3999 into its Roman numeral form.

Say: *"Different words, same meaning. The vector search finds the saved tool
(similarity ≥ 0.85), so it skips the LLM, gate and sandbox entirely and returns
in milliseconds, using zero LLM tokens."*

## 4. Human-in-the-loop control

In **Skill Registry**, click **Approve** on a tool, then **Unload** another.
Say: *"A human stays in control — tools can be approved or removed live without
restarting the server."*

## 5. Security (show the numbers, not live)

Show `docs/figures/results_dry_vs_live.png`: 5/5 attack attempts (`os.system`,
`subprocess`, `eval`, reading `/etc/passwd`, smuggling `socket` via `__import__`) were
blocked by the AST gate. You can also run them live in a terminal:

```bash
pytest -v tests/test_ast_validator.py
```

## Offline mode — tasks it knows

Offline mode only knows the 20 benchmark tasks in `benchmarks/tasks.json`
(paste the `description` text exactly). Other good ones:

- Slugifies a text string into a lowercase, hyphen-separated, URL-safe slug.
- Checks whether two strings are anagrams of each other, ignoring case and whitespace.
- Computes the Levenshtein edit distance between two strings.

In live mode you can type anything, e.g. *"convert a temperature from Celsius to Fahrenheit"*.

## If something goes wrong

| Problem | Fix |
|---|---|
| Forge fails with "Tool Architect call failed" | Internet or Gemini quota. Restart backend in offline mode. |
| Docker permission error | Run the backend through `sg docker -c "..."` as shown. |
| Dashboard shows nothing | Check Terminal 1 is running on port 8000. |
| Want an empty registry again | Stop the backend, `rm -rf qdrant_storage_offline`, start it again. |
