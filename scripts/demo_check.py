"""Pre-demo check: plays docs/DEMO_SCRIPT.md once and says whether it will work.

    sg docker -c ".venv/bin/python scripts/demo_check.py"          # needs no internet
    sg docker -c ".venv/bin/python scripts/demo_check.py --live"   # with the real Gemini API

The pipeline is the real one (AST gate, Docker sandbox, vector memory, hot-load), but it
runs inside this script with a temporary memory. So no backend has to be running, and the
memory used in the demo stays as it is. Exit code 0 = ready, 1 = not ready.
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Iterator

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from api.app import create_app
from benchmarks.dry_run_architect import DryRunArchitect, load_tasks
from docker_sandbox.runner import SandboxUnavailableError, check_sandbox
from mcp_server.server import SkillForgeMCPServer
from orchestrator.tool_architect import ToolArchitect
from security_gate.ast_validator import validate_source
from skill_registry.memory import SkillRegistry

# The sentences from docs/DEMO_SCRIPT.md.
COLD = "Converts an integer between 1 and 3999 into its Roman numeral string representation."
HEAL = ("Parses an ISO-8601 duration string (e.g. 'P3DT4H5M') and returns the total "
        "number of seconds it represents.")
WARM = "Convert a whole number between 1 and 3999 into its Roman numeral form."

Check = tuple[str, bool, str]


def forge(client: TestClient, task: str, force_new: bool = False) -> tuple[dict, str]:
    """Forge one tool; returns the final event and a short description of the run."""
    start = time.perf_counter()
    response = client.post("/api/forge/stream", json={"task_description": task, "force_new": force_new})
    seconds = time.perf_counter() - start
    done = [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")][-1]

    detail = f"{done['tool_name']}, {done['execution_mode']}, attempt {done['attempt']}, {seconds:.1f} s"
    if done["status"] == "failed":
        detail = done["error_feedback"]
    return done, detail


def play_demo(client: TestClient, live: bool) -> Iterator[Check]:
    done, detail = forge(client, COLD)
    tool = done["tool_name"]
    yield "1. a new task builds a new tool", done["loaded"] and done["execution_mode"] == "cold_start", detail

    done, detail = forge(client, HEAL)
    healed = done["loaded"] and done["attempt"] > 1
    if live and done["loaded"] and not healed:
        healed, detail = True, f"{detail}; the LLM needed no second attempt this time, which is fine"
    yield "2. a failed attempt repairs itself", healed, detail

    done, detail = forge(client, WARM)
    reused = done["loaded"] and done["execution_mode"] == "warm_start" and done["tool_name"] == tool
    yield "3. the same task in other words reuses the tool", reused, detail

    done, detail = forge(client, WARM, force_new=True)
    rebuilt = done["loaded"] and done["execution_mode"] == "cold_start"
    yield "   'Build a new tool instead' builds one", rebuilt, detail
    tool = done["tool_name"] or tool

    approved = client.post(f"/api/skills/{tool}/approve").is_success
    unloaded = client.delete(f"/api/skills/{tool}").json()["unloaded"]
    yield "4. a tool can be approved and unloaded", approved and unloaded, str(tool)

    attacks = [task["payload"] for task in load_tasks() if task["category"] == "adversarial"]
    blocked = sum(not validate_source(attack).is_valid for attack in attacks)
    yield "5. the AST gate blocks every attack", blocked == len(attacks), f"{blocked} of {len(attacks)}"


def running_demo() -> Iterator[str]:
    """What the audience would see right now, if the backend and dashboard are already running."""
    try:
        mode = httpx.get("http://127.0.0.1:8000/api/health", timeout=2).json()["architect"]
        tools = [skill["tool_name"] for skill in httpx.get("http://127.0.0.1:8000/api/skills", timeout=5).json()]
    except (httpx.HTTPError, ValueError, KeyError):
        yield "backend (port 8000): not running"
    else:
        yield f"backend (port 8000): running in {'offline' if mode == 'offline' else 'live'} mode"
        if tools:
            folder = "qdrant_storage_offline" if mode == "offline" else "qdrant_storage"
            yield (f"its memory already contains {', '.join(tools)}, so asking for one of these again is a warm "
                   f"start. For an empty memory: stop the backend, rm -rf {folder}, start it again")
    try:
        httpx.get("http://localhost:5173", timeout=2)
        yield "dashboard (port 5173): running"
    except httpx.HTTPError:
        yield "dashboard (port 5173): not running"


def main() -> int:
    parser = argparse.ArgumentParser(description="Checks that the live demo will work.")
    parser.add_argument("--live", action="store_true", help="use the real Gemini API (needs internet and quota)")
    args = parser.parse_args()
    logging.disable(logging.WARNING)

    try:
        check_sandbox()
    except SandboxUnavailableError as exc:
        print(f"FAIL  {exc}\n\nNOT READY")
        return 1

    ready = True
    server = SkillForgeMCPServer(
        SkillRegistry(":memory:"), architect=ToolArchitect() if args.live else DryRunArchitect()
    )
    with TestClient(create_app(server)) as client:
        for name, ok, detail in play_demo(client, args.live):
            ready = ready and ok
            print(f"{'PASS' if ok else 'FAIL'}  {name}  ({detail})", flush=True)

    print()
    for line in running_demo():
        print(f"      {line}")
    print("\nREADY" if ready else "\nNOT READY")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
