"""LangGraph self-healing orchestrator for the Skill Forge closed loop.

Wires the 5-stage architecture into a cyclic state machine: semantic skill
lookup, cold-start synthesis via the Tool Architect, the deterministic AST
security gate, the ephemeral Docker sandbox, and hot-registry commit. A
failure at any stage after lookup uses up one attempt and feeds its exact
violation or traceback back into synthesis, for up to `max_attempts` total
tries before the run terminates as failed.
"""

import logging
import threading
import uuid
from typing import Annotated, Any, Callable, Literal, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from pydantic import StringConstraints

from docker_sandbox.runner import SandboxUnavailableError, run_in_sandbox
from orchestrator.tool_architect import HopelessError, SynthesizedToolBundle, ToolArchitect
from security_gate.ast_validator import check_tool, find_entrypoint
from skill_registry.memory import SkillRecord, SkillRegistry

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3

# What the web API and the MCP server accept as a request for a tool.
TaskDescription = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]

# Choosing a free name and saving a tool under it must not mix with another run doing the same.
_registering = threading.Lock()


class OrchestratorState(TypedDict):
    task_description: str
    force_new: bool  # skip the lookup and build a new tool even if one matches
    execution_mode: Literal["pending", "warm_start", "cold_start"]
    matched_skill: SkillRecord | None
    match_score: float | None
    attempt: int
    max_attempts: int
    bundle: SynthesizedToolBundle | None
    audit_result: Any
    sandbox_result: Any
    error_feedback: str | None  # why the latest stage failed, None if it passed
    # The last code that failed a check and the full report on it: what the
    # architect gets to repair. Survives a network error in between.
    failed_bundle: SynthesizedToolBundle | None
    failure_report: str | None
    status: Literal["running", "succeeded", "failed"]
    registered_skill: SkillRecord | None


def new_run(
    task_description: str, max_attempts: int = MAX_ATTEMPTS, force_new: bool = False
) -> OrchestratorState:
    """The state every forge run starts from."""
    return {
        "task_description": task_description,
        "force_new": force_new,
        "execution_mode": "pending",
        "matched_skill": None,
        "match_score": None,
        "attempt": 1,
        "max_attempts": max_attempts,
        "bundle": None,
        "audit_result": None,
        "sandbox_result": None,
        "error_feedback": None,
        "failed_bundle": None,
        "failure_report": None,
        "status": "running",
        "registered_skill": None,
    }


def run_config(thread_id: str, max_attempts: int = MAX_ATTEMPTS) -> dict:
    # Four stages per attempt plus lookup and fail; LangGraph stops at 25 steps by default.
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": 4 * max_attempts + 10}


def _format_audit_feedback(audit_result: Any) -> str:
    lines = ["AST security gate violations:"]
    for v in audit_result.violations:
        lines.append(f"- line {v.line} [{v.rule}]: {v.detail}")
    return "\n".join(lines)


def _format_sandbox_feedback(sandbox_result: Any) -> str:
    lines = [
        f"Sandbox execution failed (exit_code={sandbox_result.exit_code}, "
        f"timed_out={sandbox_result.timed_out})"
    ]
    if sandbox_result.timed_out:
        lines.append("The tests took too long. Use faster code and fewer or smaller test inputs.")
    elif sandbox_result.exit_code == 137:
        lines.append("The process was killed, most likely because it used more than 256 MB of memory.")
    elif sandbox_result.exit_code == 0:
        lines.append("No test ran. The test suite needs at least one test that is not skipped.")
    if sandbox_result.stdout:
        lines.append(f"stdout:\n{sandbox_result.stdout}")
    if sandbox_result.stderr:
        lines.append(f"stderr:\n{sandbox_result.stderr}")
    return "\n".join(lines)


def _use_up_attempt(state: OrchestratorState, feedback: str) -> dict:
    """The attempt failed: move on to the next one, or end the run after the last."""
    if state["attempt"] < state["max_attempts"]:
        return {"error_feedback": feedback, "attempt": state["attempt"] + 1}
    return {"error_feedback": feedback, "status": "failed"}


def _reject(state: OrchestratorState, feedback: str) -> dict:
    """The generated code failed a check: hand it back for repair."""
    bundle = state["bundle"]
    # The mistake is often in the test file, so the architect must see that too.
    report = f"{feedback}\n\nThe test_code of that attempt was:\n\n```python\n{bundle.test_code}\n```"
    return {"failed_bundle": bundle, "failure_report": report, **_use_up_attempt(state, feedback)}


def _refuse_unsafe(skill: SkillRecord) -> None:
    if not check_tool(skill.tool_name, skill.source_code, skill.function).is_valid:
        raise ValueError("today's security gate refuses its code")


def build_skill_forge_graph(
    registry: SkillRegistry,
    architect: ToolArchitect,
    commit: Callable[[SkillRecord], Any] | None = None,
    load: Callable[[SkillRecord], Any] = _refuse_unsafe,
):
    """Compile the pipeline.

    commit: publishes a finished skill (default: save it in the registry).
    load: gets a saved skill ready for use; raises if it is not usable any more.
    """
    commit = commit or registry.register_skill

    def is_usable(skill: SkillRecord) -> bool:
        try:
            load(skill)
        except Exception as exc:
            logger.warning("Building a new tool, because the saved '%s' cannot be used: %s", skill.tool_name, exc)
            return False
        return True

    def lookup_node(state: OrchestratorState) -> dict:
        match = None
        if not state["force_new"]:
            match = registry.lookup_skill(state["task_description"], accept=is_usable)
        if match is None:
            return {"execution_mode": "cold_start", "attempt": 1}
        return {
            "execution_mode": "warm_start",
            "matched_skill": match.skill,
            "match_score": match.score,
            "status": "succeeded",
        }

    def synthesize_node(state: OrchestratorState) -> dict:
        failed_bundle = state["failed_bundle"]
        try:
            bundle = architect.synthesize(
                state["task_description"],
                attempt=state["attempt"],
                prior_code=failed_bundle.tool_code if failed_bundle else None,
                error_feedback=state["failure_report"],
            )
        except HopelessError as exc:
            return {"bundle": None, "error_feedback": f"Tool Architect call failed: {exc}", "status": "failed"}
        except Exception as exc:
            # Provider failures (rate limit, overload, unparseable response) use up
            # an attempt like any other failure instead of crashing the run.
            return {"bundle": None, **_use_up_attempt(state, f"Tool Architect call failed: {exc}")}
        return {"bundle": bundle, "error_feedback": None}

    def security_gate_node(state: OrchestratorState) -> dict:
        bundle = state["bundle"]
        result = check_tool(bundle.tool_name, bundle.tool_code)
        if result.is_valid:
            return {"audit_result": result, "error_feedback": None}
        return {"audit_result": result, **_reject(state, _format_audit_feedback(result))}

    def sandbox_node(state: OrchestratorState) -> dict:
        bundle = state["bundle"]
        try:
            result = run_in_sandbox(
                bundle.tool_code,
                bundle.test_code,
                capability_lease=state["audit_result"].capability_lease,
            )
        except SandboxUnavailableError as exc:
            # New code cannot fix a missing Docker, so don't spend attempts on it.
            return {"error_feedback": str(exc), "status": "failed"}
        if result.passed:
            return {"sandbox_result": result, "error_feedback": None}
        return {"sandbox_result": result, **_reject(state, _format_sandbox_feedback(result))}

    def register_node(state: OrchestratorState) -> dict:
        bundle = state["bundle"]
        with _registering:
            tool_name = registry.free_name(bundle.tool_name, state["task_description"], state["force_new"])
            record = SkillRecord(
                skill_id=str(uuid.uuid4()),
                tool_name=tool_name,
                description=bundle.description,
                request=state["task_description"],
                forced=state["force_new"],
                source_code=bundle.tool_code,
                file_path=f"synthesized_tools/{tool_name}.py",
                capability_lease=state["audit_result"].capability_lease,
                function=find_entrypoint(bundle.tool_name, bundle.tool_code),
            )
            try:
                commit(record)
            except ValueError as exc:  # the tool's own fault, e.g. an argument that is not JSON
                return _reject(state, f"The tool passed its tests, but an MCP client could not use it: {exc}")
            except Exception as exc:  # new code cannot fix a full disk or a missing Docker
                return {"error_feedback": f"The finished tool could not be saved: {exc}", "status": "failed"}
        return {"registered_skill": record, "status": "succeeded", "error_feedback": None}

    def fail_node(state: OrchestratorState) -> dict:
        return {"status": "failed"}

    def route_after_lookup(state: OrchestratorState) -> Literal["warm_start", "cold_start"]:
        return state["execution_mode"]

    def route_after_stage(state: OrchestratorState) -> Literal["passed", "retry", "failed"]:
        if state["error_feedback"] is None:
            return "passed"
        return "failed" if state["status"] == "failed" else "retry"

    graph = StateGraph(OrchestratorState)
    graph.add_node("lookup", lookup_node)
    graph.add_node("synthesize", synthesize_node)
    graph.add_node("security_gate", security_gate_node)
    graph.add_node("sandbox", sandbox_node)
    graph.add_node("register", register_node)
    graph.add_node("fail", fail_node)

    graph.add_edge(START, "lookup")
    graph.add_conditional_edges(
        "lookup",
        route_after_lookup,
        {"warm_start": END, "cold_start": "synthesize"},
    )
    for stage, next_stage in [
        ("synthesize", "security_gate"),
        ("security_gate", "sandbox"),
        ("sandbox", "register"),
        ("register", END),
    ]:
        graph.add_conditional_edges(
            stage,
            route_after_stage,
            {"passed": next_stage, "retry": "synthesize", "failed": "fail"},
        )
    graph.add_edge("fail", END)

    return graph.compile(checkpointer=MemorySaver())


def run_skill_forge(
    task_description: str,
    registry: SkillRegistry | None = None,
    architect: ToolArchitect | None = None,
    max_attempts: int = MAX_ATTEMPTS,
    thread_id: str = "default",
    commit: Callable[[SkillRecord], Any] | None = None,
    force_new: bool = False,
) -> OrchestratorState:
    registry = registry or SkillRegistry()
    architect = architect or ToolArchitect()
    compiled = build_skill_forge_graph(registry, architect, commit)
    return compiled.invoke(
        new_run(task_description, max_attempts, force_new),
        config=run_config(thread_id, max_attempts),
    )
