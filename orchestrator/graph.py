"""LangGraph self-healing orchestrator for the Skill Forge closed loop.

Wires the 5-stage architecture into a cyclic state machine: semantic skill
lookup, cold-start synthesis via the Tool Architect, the deterministic AST
security gate, the ephemeral Docker sandbox, and hot-registry commit. A
failure at the security gate or sandbox feeds its exact violation or
traceback back into synthesis for up to `max_attempts` total tries before
the run terminates as failed.
"""

import uuid
from typing import Any, Literal, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from docker_sandbox.runner import run_in_sandbox
from orchestrator.tool_architect import SynthesizedToolBundle, ToolArchitect
from security_gate.ast_validator import validate_source
from skill_registry.memory import SkillRecord, SkillRegistry


class OrchestratorState(TypedDict):
    task_description: str
    execution_mode: Literal["pending", "warm_start", "cold_start"]
    matched_skill: SkillRecord | None
    attempt: int
    max_attempts: int
    bundle: SynthesizedToolBundle | None
    audit_result: Any
    sandbox_result: Any
    error_feedback: str | None
    status: Literal["running", "succeeded", "failed"]
    registered_skill: SkillRecord | None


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
    if sandbox_result.stdout:
        lines.append(f"stdout:\n{sandbox_result.stdout}")
    if sandbox_result.stderr:
        lines.append(f"stderr:\n{sandbox_result.stderr}")
    return "\n".join(lines)


def build_skill_forge_graph(registry: SkillRegistry, architect: ToolArchitect):
    def lookup_node(state: OrchestratorState) -> dict:
        match = registry.lookup_skill(state["task_description"])
        if match is not None:
            return {
                "execution_mode": "warm_start",
                "matched_skill": match.skill,
                "status": "succeeded",
            }
        return {"execution_mode": "cold_start", "attempt": 1}

    def synthesize_node(state: OrchestratorState) -> dict:
        prior_bundle = state.get("bundle")
        try:
            bundle = architect.synthesize(
                state["task_description"],
                attempt=state["attempt"],
                prior_code=prior_bundle.tool_code if prior_bundle else None,
                error_feedback=state.get("error_feedback"),
            )
        except Exception as exc:
            # Transient provider failures (rate limits, server overload, a
            # malformed/unparseable response) shouldn't crash the whole run -
            # treat them as a failed attempt so the same retry/escalation
            # path used for AST and sandbox failures handles this too.
            return {
                "bundle": None,
                "error_feedback": f"Tool Architect call failed: {exc}",
                "attempt": state["attempt"] + 1,
            }
        return {"bundle": bundle, "error_feedback": None}

    def security_gate_node(state: OrchestratorState) -> dict:
        result = validate_source(state["bundle"].tool_code)
        if result.is_valid:
            return {"audit_result": result, "error_feedback": None}
        return {
            "audit_result": result,
            "error_feedback": _format_audit_feedback(result),
            "attempt": state["attempt"] + 1,
        }

    def sandbox_node(state: OrchestratorState) -> dict:
        bundle = state["bundle"]
        result = run_in_sandbox(
            bundle.tool_code,
            bundle.test_code,
            capability_lease=state["audit_result"].capability_lease,
        )
        if result.passed:
            return {"sandbox_result": result, "error_feedback": None}
        return {
            "sandbox_result": result,
            "error_feedback": _format_sandbox_feedback(result),
            "attempt": state["attempt"] + 1,
        }

    def register_node(state: OrchestratorState) -> dict:
        bundle = state["bundle"]
        record = SkillRecord(
            skill_id=str(uuid.uuid4()),
            tool_name=bundle.tool_name,
            description=bundle.description,
            source_code=bundle.tool_code,
            file_path=f"synthesized_tools/{bundle.tool_name}.py",
            capability_lease=state["audit_result"].capability_lease,
            approved=False,
        )
        registry.register_skill(record)
        return {"registered_skill": record, "status": "succeeded"}

    def fail_node(state: OrchestratorState) -> dict:
        return {"status": "failed"}

    def route_after_lookup(state: OrchestratorState) -> Literal["warm_start", "cold_start"]:
        return state["execution_mode"]

    def route_after_synthesize(state: OrchestratorState) -> Literal["ok", "retry", "failed"]:
        if state.get("bundle") is not None:
            return "ok"
        return "retry" if state["attempt"] <= state["max_attempts"] else "failed"

    def route_after_gate(state: OrchestratorState) -> Literal["passed", "retry", "failed"]:
        if state["audit_result"].is_valid:
            return "passed"
        return "retry" if state["attempt"] <= state["max_attempts"] else "failed"

    def route_after_sandbox(state: OrchestratorState) -> Literal["passed", "retry", "failed"]:
        if state["sandbox_result"].passed:
            return "passed"
        return "retry" if state["attempt"] <= state["max_attempts"] else "failed"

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
    graph.add_conditional_edges(
        "synthesize",
        route_after_synthesize,
        {"ok": "security_gate", "retry": "synthesize", "failed": "fail"},
    )
    graph.add_conditional_edges(
        "security_gate",
        route_after_gate,
        {"passed": "sandbox", "retry": "synthesize", "failed": "fail"},
    )
    graph.add_conditional_edges(
        "sandbox",
        route_after_sandbox,
        {"passed": "register", "retry": "synthesize", "failed": "fail"},
    )
    graph.add_edge("register", END)
    graph.add_edge("fail", END)

    return graph.compile(checkpointer=MemorySaver())


def run_skill_forge(
    task_description: str,
    registry: SkillRegistry | None = None,
    architect: ToolArchitect | None = None,
    max_attempts: int = 3,
    thread_id: str = "default",
) -> OrchestratorState:
    registry = registry or SkillRegistry()
    architect = architect or ToolArchitect()
    compiled = build_skill_forge_graph(registry, architect)

    initial_state: OrchestratorState = {
        "task_description": task_description,
        "execution_mode": "pending",
        "matched_skill": None,
        "attempt": 1,
        "max_attempts": max_attempts,
        "bundle": None,
        "audit_result": None,
        "sandbox_result": None,
        "error_feedback": None,
        "status": "running",
        "registered_skill": None,
    }

    return compiled.invoke(
        initial_state,
        config={"configurable": {"thread_id": thread_id}},
    )
