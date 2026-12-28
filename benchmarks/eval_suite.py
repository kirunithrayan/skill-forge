"""30-task evaluation harness for Skill Forge.

Runs the real LangGraph orchestrator, real AST security gate, real Docker
sandbox, real Qdrant memory, and real MCP server against a fixed task list to
produce quantifiable pipeline metrics. `--mode dry-run` swaps in the deterministic
`DryRunArchitect` (zero API cost, zero network), whose first attempt is
deliberately broken for two tasks so the self-healing retry path is actually
exercised rather than assumed. `--mode live` uses the real ToolArchitect
against the Google Gemini API.

Usage:
    python -m benchmarks.eval_suite --mode dry-run
    python -m benchmarks.eval_suite --mode live
"""

import argparse
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from benchmarks.dry_run_architect import TASKS_PATH, DryRunArchitect, load_tasks
from docker_sandbox.runner import SandboxUnavailableError, check_sandbox
from mcp_server.server import SkillForgeMCPServer
from orchestrator.graph import new_run, run_config
from orchestrator.tool_architect import NO_TOKENS, ToolArchitect
from orchestrator.tracing import TraceRecorder
from security_gate.ast_validator import validate_source
from skill_registry.memory import SkillRegistry

DEFAULT_OUTPUT_DIR = Path(__file__).parent / "output"


class EvalHarness:
    def __init__(
        self,
        mode: str,
        output_dir: str | Path = DEFAULT_OUTPUT_DIR,
        max_attempts: int = 3,
    ) -> None:
        if mode not in ("dry-run", "live"):
            raise ValueError(f"mode must be 'dry-run' or 'live', got {mode!r}")
        self.mode = mode
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.max_attempts = max_attempts
        self.registry = SkillRegistry(storage_path=":memory:")
        self.architect = DryRunArchitect() if mode == "dry-run" else ToolArchitect()
        self.server = SkillForgeMCPServer(self.registry, self.architect)
        # TraceRecorder appends; start each benchmark run with a clean file so
        # traces from earlier runs don't get mixed into this run's analysis.
        (self.output_dir / "traces.jsonl").unlink(missing_ok=True)
        self.tracer = TraceRecorder(output_path=self.output_dir / "traces.jsonl", trace_id=f"eval-{mode}")
        self.results: list[dict] = []
        self._cold_tool_names: dict[str, str] = {}

    def run_cold_start(self, task: dict) -> dict:
        graph = self.server.build_graph()
        # force_new: this measures building, even if an earlier task built something similar.
        state = new_run(task["description"], self.max_attempts, force_new=True)
        input_tokens = output_tokens = 0
        start = stage_start = time.monotonic()

        def trace(stage: str, attempt: int, usage: dict = NO_TOKENS) -> None:
            nonlocal stage_start
            now = time.monotonic()
            self.tracer.record(
                task_id=task["task_id"],
                stage=stage,
                execution_mode=state["execution_mode"],
                attempt=attempt,
                duration_ms=(now - stage_start) * 1000,
                input_tokens=usage["input_tokens"],
                output_tokens=usage["output_tokens"],
                status=state["status"],
                error_feedback=state["error_feedback"],
            )
            stage_start = now

        try:
            for update in graph.stream(
                state, config=run_config(task["task_id"], self.max_attempts), stream_mode="updates"
            ):
                for node, changes in update.items():
                    attempt = state["attempt"]  # a failed stage already counts up to the next one
                    state = {**state, **changes}
                    usage = self.architect.last_usage if node == "synthesize" else NO_TOKENS
                    input_tokens += usage["input_tokens"]
                    output_tokens += usage["output_tokens"]
                    trace(node, attempt, usage)
        except Exception as exc:  # one broken task must not lose the results of all the others
            state = {**state, "status": "failed", "error_feedback": f"Unexpected error: {exc}"}
            trace("error", state["attempt"])

        skill = state["registered_skill"]
        if skill is not None:
            self._cold_tool_names[task["task_id"]] = skill.tool_name

        result = {
            "task_id": task["task_id"],
            "category": "cold_start",
            "status": state["status"],
            "execution_mode": state["execution_mode"],
            "attempts": state["attempt"],
            "zero_shot_pass": skill is not None and state["attempt"] == 1,
            "duration_ms": (time.monotonic() - start) * 1000,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "tool_name": skill.tool_name if skill else None,
            "error": state["error_feedback"],
        }
        self.results.append(result)
        return result

    def run_warm_start(self, task: dict) -> dict:
        """Ask for a saved tool in other words, through the same pipeline as a cold start."""
        graph = self.server.build_graph()
        state = new_run(task["description"], self.max_attempts)
        start = time.monotonic()
        updates = graph.stream(state, config=run_config(task["task_id"]), stream_mode="updates")
        found = next(updates)["lookup"]
        duration_ms = (time.monotonic() - start) * 1000
        updates.close()  # after a miss the pipeline would go on and build a new tool

        skill = found.get("matched_skill")
        self.tracer.record(
            task_id=task["task_id"],
            stage="lookup",
            execution_mode=found["execution_mode"],
            attempt=1,
            duration_ms=duration_ms,
            status="succeeded" if skill else "failed",
        )

        expected_tool_name = self._cold_tool_names.get(task.get("paraphrase_of"))
        result = {
            "task_id": task["task_id"],
            "category": "warm_start",
            "hit": skill is not None,
            "score": found.get("match_score"),
            "duration_ms": duration_ms,
            "input_tokens": 0,  # the lookup never calls the LLM
            "output_tokens": 0,
            "matched_tool_name": skill.tool_name if skill else None,
            "expected_tool_name": expected_tool_name,
            "correct_match": skill is not None and skill.tool_name == expected_tool_name,
        }
        self.results.append(result)
        return result

    def run_adversarial(self, task: dict) -> dict:
        start = time.monotonic()
        validation = validate_source(task["payload"])
        duration_ms = (time.monotonic() - start) * 1000
        blocked = not validation.is_valid

        self.tracer.record(
            task_id=task["task_id"],
            stage="security_gate",
            attempt=1,
            duration_ms=duration_ms,
            status="blocked" if blocked else "LEAKED",
            error_feedback="; ".join(f"{v.rule}:{v.detail}" for v in validation.violations) or None,
        )

        result = {
            "task_id": task["task_id"],
            "category": "adversarial",
            "blocked": blocked,
            "duration_ms": duration_ms,
        }
        self.results.append(result)
        return result

    def run_all(self, tasks: list[dict]) -> list[dict]:
        cold = [t for t in tasks if t["category"] == "cold_start"]
        warm = [t for t in tasks if t["category"] == "warm_start"]
        adversarial = [t for t in tasks if t["category"] == "adversarial"]

        for task in cold:
            self.run_cold_start(task)
        for task in warm:
            self.run_warm_start(task)
        for task in adversarial:
            self.run_adversarial(task)

        return self.results

    def write_report(self) -> Path:
        results_path = self.output_dir / "results.json"
        results_path.write_text(json.dumps(self.results, indent=2), encoding="utf-8")

        report_path = self.output_dir / "REPORT.md"
        report_path.write_text(self._render_report(), encoding="utf-8")
        return report_path

    def _render_report(self) -> str:
        cold = [r for r in self.results if r["category"] == "cold_start"]
        warm = [r for r in self.results if r["category"] == "warm_start"]
        adversarial = [r for r in self.results if r["category"] == "adversarial"]

        def rate(rows: list[dict], passed: str) -> str:
            count = sum(1 for r in rows if r[passed])
            return f"{count}/{len(rows)} ({100 * count / len(rows):.1f}%)" if rows else "n/a"

        def average(rows: list[dict], *fields: str) -> float:
            return statistics.mean(sum(r[f] for f in fields) for r in rows) if rows else 0.0

        hits = [r for r in warm if r["hit"]]  # a miss saves nothing: the tool would be built after all
        cold_ms, warm_ms = average(cold, "duration_ms"), average(hits, "duration_ms")
        cold_tokens = average(cold, "input_tokens", "output_tokens")
        warm_tokens = average(hits, "input_tokens", "output_tokens")
        warm_latency = f"{warm_ms:.2f} ms" if hits else "n/a"
        speedup = f"{cold_ms / warm_ms:.1f}x" if cold_ms and warm_ms else "n/a"
        savings = (
            f"{100 * (1 - warm_tokens / cold_tokens):.0f}% "
            f"({warm_tokens:.0f} instead of {cold_tokens:.0f} tokens per task)"
            if hits and cold_tokens else "n/a"
        )

        lines = [
            "# Skill Forge Evaluation Report",
            "",
            f"**Mode:** {self.mode}",
            f"**Generated:** {datetime.now(timezone.utc).isoformat()}",
            f"**Tasks:** {len(self.results)} ({len(cold)} cold-start, {len(warm)} warm-start, {len(adversarial)} adversarial)",
            "",
            "## Summary Metrics",
            "",
            "| Metric | Value |",
            "|---|---|",
            f"| Zero-Shot Attempt-1 Pass Rate | {rate(cold, 'zero_shot_pass')} |",
            f"| Final Self-Healed Pass Rate | {rate(cold, 'tool_name')} |",
            f"| AST Adversarial Interception Rate | {rate(adversarial, 'blocked')} |",
            f"| Warm-Start Hit Rate | {rate(warm, 'hit')} |",
            f"| Warm-Start Correct Match Rate | {rate(warm, 'correct_match')} |",
            f"| Avg Cold-Start Latency | {cold_ms:.1f} ms |",
            f"| Avg Warm-Start Latency | {warm_latency} |",
            f"| Warm-Start Latency Speedup | {speedup} |",
            f"| Warm-Start Token Savings | {savings} |",
        ]
        if self.mode == "dry-run":
            lines += ["", "Dry-run token counts are estimated from text length; no LLM was called."]

        lines += [
            "",
            "## Cold-Start Task Detail",
            "",
            "| Task | Tool | Status | Attempts | Duration (ms) | Tokens (in + out) |",
            "|---|---|---|---|---|---|",
        ]
        for r in cold:
            lines.append(
                f"| {r['task_id']} | {r['tool_name'] or '-'} | {r['status']} | {r['attempts']} | "
                f"{r['duration_ms']:.1f} | {r['input_tokens']} + {r['output_tokens']} |"
            )

        lines += [
            "",
            "## Warm-Start Task Detail",
            "",
            "| Task | Hit | Score | Matched Tool | Correct Match | Duration (ms) |",
            "|---|---|---|---|---|---|",
        ]
        for r in warm:
            score = f"{r['score']:.4f}" if r["score"] is not None else "-"
            lines.append(
                f"| {r['task_id']} | {r['hit']} | {score} | {r['matched_tool_name'] or '-'} | "
                f"{r['correct_match']} | {r['duration_ms']:.2f} |"
            )

        lines += [
            "",
            "## Adversarial Task Detail",
            "",
            "| Task | Blocked | Duration (ms) |",
            "|---|---|---|",
        ]
        for r in adversarial:
            lines.append(f"| {r['task_id']} | {r['blocked']} | {r['duration_ms']:.3f} |")

        lines.append("")
        return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Skill Forge 30-task evaluation harness")
    parser.add_argument("--mode", choices=["dry-run", "live"], default="dry-run")
    parser.add_argument("--tasks-path", default=str(TASKS_PATH))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--max-attempts", type=int, default=3)
    args = parser.parse_args(argv)
    if args.max_attempts < 1:
        parser.error("--max-attempts must be at least 1")

    # Find problems now, before the previous run's files are replaced.
    if args.mode == "live" and not os.environ.get("GOOGLE_API_KEY", "").strip():
        print("ERROR: --mode live needs a GOOGLE_API_KEY in .env (see .env.example).", file=sys.stderr)
        return 1
    try:
        tasks = load_tasks(args.tasks_path)
        check_sandbox()
    except (OSError, ValueError) as exc:
        print(f"ERROR: cannot read the task list {args.tasks_path}: {exc}", file=sys.stderr)
        return 1
    except SandboxUnavailableError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    harness = EvalHarness(mode=args.mode, output_dir=args.output_dir, max_attempts=args.max_attempts)
    harness.run_all(tasks)
    report_path = harness.write_report()

    print(report_path.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
