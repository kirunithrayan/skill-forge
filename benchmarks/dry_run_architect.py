"""A stand-in for the LLM: answers the benchmark's 20 tasks from prepared files.

Used by `eval_suite --mode dry-run` and by the dashboard's offline mode. It needs no
network and always gives the same answer. For a task's tool, `dry_run_tools/` holds

    <tool>.py            the tool
    <tool>_tests.py      its test suite
    <tool>_attempt_1.py  only for two tools: a deliberately broken first attempt, so
                         that the self-healing retry really happens. One imports a
                         forbidden module (stopped by the AST gate), the other compares
                         version numbers as text (fails its tests in the sandbox).
"""

import json
import re
from pathlib import Path

from orchestrator.tool_architect import NO_TOKENS, HopelessError, SynthesizedToolBundle

TASKS_PATH = Path(__file__).parent / "tasks.json"
TOOLS_DIR = Path(__file__).parent / "dry_run_tools"


def load_tasks(path: str | Path = TASKS_PATH) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _key(text: str) -> str:
    """The bare words, so a missing full stop or a curly quote makes no difference."""
    return " ".join(re.findall(r"\w+", text.casefold()))


class DryRunArchitect:
    """Deterministic, zero-API-cost stand-in for ToolArchitect."""

    def __init__(self) -> None:
        self.last_usage: dict = dict(NO_TOKENS)
        tasks = load_tasks()
        cold = {task["task_id"]: task for task in tasks if task["category"] == "cold_start"}
        self._tasks = {_key(task["description"]): task for task in cold.values()}
        # The reworded tasks, too: in the demo, "Build a new tool instead" asks for one of them.
        self._tasks.update(
            (_key(task["description"]), cold[task["paraphrase_of"]]) for task in tasks if "paraphrase_of" in task
        )

    def synthesize(
        self,
        task_description: str,
        attempt: int = 1,
        prior_code: str | None = None,
        error_feedback: str | None = None,
    ) -> SynthesizedToolBundle:
        self.last_usage = dict(NO_TOKENS)
        task = self._tasks.get(_key(task_description))
        if task is None:
            raise HopelessError(
                "Offline mode only knows the 20 tasks in benchmarks/tasks.json. "
                f"Paste one of those descriptions; this one is not among them: {task_description!r}"
            )

        tool_name = task["tool_name"]
        tool_file = TOOLS_DIR / f"{tool_name}.py"
        broken_file = TOOLS_DIR / f"{tool_name}_attempt_1.py"
        if attempt == 1 and broken_file.exists():
            tool_file = broken_file
        tool_code = tool_file.read_text(encoding="utf-8")
        test_code = (TOOLS_DIR / f"{tool_name}_tests.py").read_text(encoding="utf-8")

        # No LLM is called, so these are only estimates (about 4 characters per token).
        self.last_usage = {
            "input_tokens": 180 + len(task_description) // 4,
            "output_tokens": (len(tool_code) + len(test_code)) // 4,
            "model": "dry-run",
        }
        return SynthesizedToolBundle(
            tool_name=tool_name,
            description=task["description"],
            tool_code=tool_code,
            test_code=test_code,
        )
