# Live Demo Script (for evaluators)

About 5 minutes. Everything happens in the dashboard at `http://localhost:5173`.
Run all commands in the project folder.

## 0. Before the evaluators arrive (10 minutes early)

**Plug in the charger** and switch the laptop's power mode from *Power Saver* to *Balanced* or
*Performance*. In power-saver mode everything takes about twice as long.

**Step 1 — check that everything works.** This plays the whole demo once by itself,
in a temporary memory, so it leaves nothing behind:

```bash
sg docker -c ".venv/bin/python scripts/demo_check.py"
```

The last line must say `READY`.

**Step 2 — live or offline?** Try the same with the real Gemini:

```bash
sg docker -c ".venv/bin/python scripts/demo_check.py --live"
```

If it says `READY`, use live mode. If it fails or feels slow (bad Wi-Fi, Google
overloaded), use offline mode. Tell the evaluators which mode you are showing;
the badge next to the title shows it, too.

**Step 3 — start the backend (terminal 1).** Pick ONE:

```bash
# Live mode: real Gemini. Needs Wi-Fi.
sg docker -c ".venv/bin/uvicorn api.app:app --port 8000"
```

```bash
# Offline mode: no internet needed. Gemini is replaced by a deterministic stand-in;
# the AST gate, Docker sandbox, Qdrant memory and hot-load all run for real.
sg docker -c "SKILL_FORGE_ARCHITECT=offline .venv/bin/uvicorn api.app:app --port 8000"
```

**Step 4 — start the dashboard (terminal 2):**

```bash
npm --prefix frontend run dev
```

Open `http://localhost:5173`. The Skill Registry should say "No skills forged yet".
If it already lists tools, see "Empty the memory" at the end of this page.

## 1. Cold start — the system builds a brand-new tool

Paste into the box and click **Forge Tool**:

> Converts an integer between 1 and 3999 into its Roman numeral string representation.

Say: *"The system has no tool for this. Watch the blue stage: it searches its memory
and finds nothing, the LLM writes the code and its tests, the AST gate checks the code
without running it, the Docker sandbox runs the tests, and the tool goes live."*

In the **Skill Registry**, click **Inspect Code** to show what was written.

## 2. Self-healing — the first attempt fails and the system repairs itself

> Parses an ISO-8601 duration string (e.g. 'P3DT4H5M') and returns the total number of seconds it represents.

Say: *"The first attempt imported a module that is not allowed. The AST gate stopped it
and sent the exact error back to the LLM. The second attempt fixed it."* The red box
keeps showing the reason.

In offline mode the first attempt always fails here, on purpose. In live mode the LLM
often gets it right at once. Then say so, and show the retry in offline mode if you are asked.

## 3. Warm start — reusing a tool from memory, over 100× faster

Paste a *differently worded* version of task 1:

> Convert a whole number between 1 and 3999 into its Roman numeral form.

Say: *"Different words, same meaning. The vector search finds the saved tool, a second check
compares the words, and the tool is reused. No LLM call and no sandbox run: that takes
milliseconds and costs no tokens."* The page shows how good the match was.

If someone asks why there is a second check: *"To the vector search, 'Celsius to Fahrenheit' and
'Fahrenheit to Celsius' look almost the same. The second check notices the direction."*
If someone asks what happens when the memory is wrong: click **Build a new tool instead**.
The old tool stays, and the new one is saved next to it (in offline mode as `int_to_roman_2`).

## 4. Human in the loop

In the **Skill Registry**, click **Approve** on one tool and **Unload** on another.

Say: *"A human stays in control. Tools can be checked, approved and taken offline while
the server keeps running."* An approved tool that was unloaded gets a **Load** button.

## 5. Security

In a third terminal:

```bash
.venv/bin/python scripts/show_attacks.py
```

It shows five attacks (`os.system`, `subprocess`, `eval`, reading `/etc/passwd`, and
smuggling in `socket` through `__import__`) and the line where the AST gate stopped each one.

Say: *"The gate only reads the code, it never runs it. And it is not the only layer: the code
never runs inside our server. Its tests and every later call run in a fresh, locked Docker
container without our files and passwords, and without internet unless the tool needs it."*

If someone wants to try an attack, save it as a file and run
`.venv/bin/python scripts/show_attacks.py their_file.py`. If they find something that is
ALLOWED, that is a fair point: no static check is perfect, which is why there are more layers.

The benchmark results are in `docs/figures/results_dry_vs_live.png`.

## Offline mode — tasks it knows

Offline mode knows exactly the 20 tasks in `benchmarks/tasks.json` (and five of them in other
words); paste the `description` text. Some more good ones:

- Slugifies a text string into a lowercase, hyphen-separated, URL-safe slug.
- Checks whether two strings are anagrams of each other, ignoring case and whitespace.
- Computes the Levenshtein edit distance between two strings.

In live mode you can type anything, e.g. *"I need the emi for a loan"*. A tool usually
takes 10 to 15 seconds. A second attempt can take half a minute longer: if Google's bigger
model is overloaded, the system waits 25 seconds and then switches to the fast one.

## If something goes wrong

| What you see | What to do |
|---|---|
| "Tool Architect call failed" with a word about Google, the quota or the internet | Restart the backend in offline mode. |
| "Offline mode only knows the 20 tasks" | Paste one of the tasks above, or restart in live mode. |
| "Cannot reach Docker" | Docker is not running, or the command did not start with `sg docker -c`. |
| "The sandbox image ... does not exist yet" | `sg docker -c "docker build -t skill-forge-sandbox:latest -f Dockerfile.sandbox ."` |
| "Cannot reach the backend" at the top of the page | Start terminal 1. The page connects again by itself. |
| "The skill memory ... is in use by another Skill Forge process" | A backend is still running in another terminal. Stop it with Ctrl+C. |
| "address already in use" | The same: something still runs on port 8000. |

**Empty the memory:** stop the backend with Ctrl+C, delete its memory and start it again.
This removes all tools that were built in that mode.

```bash
rm -rf qdrant_storage_offline   # offline mode
```

```bash
rm -rf qdrant_storage           # live mode
```
