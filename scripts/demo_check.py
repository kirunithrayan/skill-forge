"""Pre-demo smoke test: runs the three demo-script forges against a running API.

Start the backend first (offline mode recommended for a deterministic check):
    sg docker -c "SKILL_FORGE_ARCHITECT=offline .venv/bin/uvicorn api.app:app --port 8000"
Then:
    python scripts/demo_check.py [--base http://localhost:8000]

Exit code 0 = demo is safe to run, 1 = something failed.
"""

import argparse
import json
import sys
import time

import httpx

COLD = "Converts an integer between 1 and 3999 into its Roman numeral string representation."
HEAL = ("Parses an ISO-8601 duration string (e.g. 'P3DT4H5M') and returns the total "
        "number of seconds it represents.")
WARM = "Convert a whole number between 1 and 3999 into its Roman numeral form."


def forge(client: httpx.Client, task: str) -> tuple[dict, list[dict], float]:
    events, start = [], time.perf_counter()
    with client.stream("POST", "/api/forge/stream", json={"task_description": task}) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
    return events[-1], events, time.perf_counter() - start


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    args = parser.parse_args()

    client = httpx.Client(base_url=args.base, timeout=300)
    try:
        health = client.get("/api/health", timeout=5).json()
    except httpx.HTTPError as exc:
        print(f"FAIL  backend not reachable at {args.base}: {exc}")
        return 1
    mode = health.get("architect", "?")
    print(f"backend up, architect mode: {mode}")

    checks = []

    done, _, secs = forge(client, COLD)
    checks.append(("cold start builds a new tool",
                   done["status"] == "succeeded" and done["loaded"], f"{done['execution_mode']}, {secs:.1f}s"))

    done, events, secs = forge(client, HEAL)
    healed = done["status"] == "succeeded" and done["attempt"] >= 2
    detail = f"attempt {done['attempt']}, {secs:.1f}s"
    if mode != "offline" and done["status"] == "succeeded" and done["attempt"] == 1:
        healed, detail = True, detail + " (live model passed first try; no retry needed)"
    checks.append(("self-healing retry", healed, detail))

    done, _, secs = forge(client, WARM)
    checks.append(("warm start reuses memory",
                   done["status"] == "succeeded" and done["execution_mode"] == "warm_start",
                   f"{done['execution_mode']}, {secs * 1000:.0f} ms"))

    names = {s["tool_name"] for s in client.get("/api/skills").json()}
    checks.append(("registry lists the tools", {"int_to_roman", "parse_iso8601_duration"} <= names,
                   ", ".join(sorted(names))))

    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}  ({detail})")
    ok = all(c[1] for c in checks)
    print("\nDemo is READY." if ok else "\nDemo NOT ready - see failures above.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
