"""Dynamic hot-reload FastMCP server for Skill Forge.

Wraps a FastMCP instance so verified skills from the SkillRegistry can be
loaded, swapped, and unloaded on a live server with zero restarts.

The server never executes a forged tool. It re-validates the source code with
the AST security gate before a tool goes live, and passes every call on to a
fresh Docker sandbox (docker_sandbox/runner.py). So even code that got past
the gate finds no API key, no files and no other tool next to it, and an
endless loop ends with an error message instead of a frozen server.
"""

import ast
import asyncio
import logging
import os
import threading
from typing import Any

import mcp_types
from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import Tool
from fastmcp.tools.base import ToolResult
from pydantic import Field

from docker_sandbox.runner import SandboxUnavailableError, ToolFailedError, call_tool, describe_tool, usable_schemas
from orchestrator.graph import OrchestratorState, TaskDescription, build_skill_forge_graph, new_run, run_config
from orchestrator.tool_architect import ToolArchitect
from security_gate.ast_validator import check_tool, find_entrypoint
from skill_registry.memory import SkillRecord, SkillRegistry

logger = logging.getLogger(__name__)

# SKILL_FORGE_ARCHITECT=offline swaps Gemini for the benchmark's deterministic
# DryRunArchitect (no network, no API key). Everything else -- AST gate, Docker
# sandbox, Qdrant memory, hot-load -- still runs for real. It only knows the
# benchmark task descriptions in benchmarks/tasks.json.
ARCHITECT_MODE = os.environ.get("SKILL_FORGE_ARCHITECT", "gemini").strip().lower()


class ForgedTool(Tool):
    """A forged tool as MCP clients see it. Calling it runs its code in the sandbox."""

    record: SkillRecord = Field(exclude=True)

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        skill = self.record
        try:
            result = await asyncio.to_thread(
                call_tool, skill.source_code, skill.function, skill.capability_lease, arguments
            )
        except (ToolFailedError, SandboxUnavailableError) as exc:
            raise ToolError(f"{self.name} failed: {exc}") from exc
        return self.convert_result(result)


class SkillForgeMCPServer:
    def __init__(self, registry: SkillRegistry, architect: ToolArchitect | None = None) -> None:
        # "replace": a new version of a tool takes the place of the old one in a single step.
        self.mcp = FastMCP("SkillForge", on_duplicate="replace")
        self.registry = registry
        self.architect = architect or ToolArchitect()
        self._live: dict[str, SkillRecord] = {}
        self._lock = threading.RLock()

        self._register_meta_tools()

    # --- Live tools ---

    def hot_load_skill(self, record: SkillRecord) -> str:
        """Put a skill on the live server, replacing any version already there.

        If anything goes wrong this raises and the previous version stays live.
        """
        self._publish(self._build_tool(record))
        return record.tool_name

    def _build_tool(self, record: SkillRecord) -> ForgedTool:
        """Check a skill and wrap it for FastMCP. Raises ValueError if it is unsafe or unusable."""
        validation = check_tool(record.tool_name, record.source_code, record.function)
        if not validation.is_valid:
            violations = "; ".join(f"{v.rule}: {v.detail}" for v in validation.violations)
            raise ValueError(f"Refusing to hot-load unsafe skill '{record.tool_name}': {violations}")

        function = find_entrypoint(record.function or record.tool_name, record.source_code)
        parameters, output_schema = record.parameters, record.output_schema
        if not usable_schemas(parameters, output_schema):  # a new tool; a saved one knows them already
            parameters, output_schema = describe_tool(record.source_code, function, validation.capability_lease)

        return ForgedTool(
            name=record.tool_name,
            description=_full_description(record, function),
            parameters=parameters,
            # The flag tells FastMCP clients that the value is wrapped as {"result": value}.
            output_schema={**output_schema, "x-fastmcp-wrap-result": True},
            record=record.model_copy(update={
                "function": function,
                "capability_lease": validation.capability_lease,
                "parameters": parameters,
                "output_schema": output_schema,
            }),
        )

    def _publish(self, tool: ForgedTool) -> None:
        with self._lock:
            self.mcp.local_provider.add_tool(tool)
            self._live[tool.name] = tool.record

    def unload_skill(self, tool_name: str) -> bool:
        with self._lock:
            if tool_name not in self._live:
                return False
            self.mcp.local_provider.remove_tool(tool_name)
            del self._live[tool_name]
        return True

    def is_live(self, tool_name: str) -> bool:
        return tool_name in self._live

    def sync_from_registry(self, approved_only: bool = False) -> list[str]:
        """Load every saved skill. One that cannot be loaded is skipped, not fatal."""
        for tool_name in self.registry.consolidate_bloat():
            logger.warning("Removed '%s' from the memory: another saved tool does the same", tool_name)
        loaded = []
        for record in self.registry.list_skills():
            if approved_only and not record.approved:
                continue
            try:
                loaded.append(self.hot_load_skill(record))
            except Exception as exc:
                logger.warning("Skipping saved skill '%s': %s", record.tool_name, exc)
        return loaded

    # --- Forging ---

    def commit_skill(self, record: SkillRecord) -> None:
        """Save a new skill and put it on the live server, or neither of the two."""
        tool = self._build_tool(record)            # raises if no client could use it
        self.registry.register_skill(tool.record)  # raises if it cannot be saved
        self._publish(tool)

    def build_graph(self):
        """The forge pipeline, wired so that a finished or reused skill is live on this server."""
        return build_skill_forge_graph(
            self.registry, self.architect, commit=self.commit_skill, load=self.hot_load_skill
        )

    def forge(self, task_description: str, force_new: bool = False, thread_id: str = "mcp") -> OrchestratorState:
        """Run the pipeline to the end. If it succeeds, the resulting skill is live."""
        return self.build_graph().invoke(
            new_run(task_description, force_new=force_new), config=run_config(thread_id)
        )

    def _register_meta_tools(self) -> None:
        # Names listed in security_gate.RESERVED_TOOL_NAMES, so no forged tool can take them.
        def list_forged_skills() -> list[dict]:
            """List every skill persisted in the registry, with its live-load status."""
            return [
                {
                    "tool_name": s.tool_name,
                    "description": s.description,
                    "capability_lease": s.capability_lease,
                    "approved": s.approved,
                    "usage_count": s.usage_count,
                    "live": self.is_live(s.tool_name),
                }
                for s in self.registry.list_skills()
            ]

        async def forge_and_register_tool(
            task_description: TaskDescription, ctx: Context, force_new: bool = False
        ) -> dict:
            """Run the Skill Forge synthesis loop for a task and hot-load the result live.

            A saved tool that fits is reused; set force_new to build a new one anyway.
            """
            result = await asyncio.to_thread(self.forge, task_description, force_new)
            skill = result["registered_skill"] or result["matched_skill"]
            if skill is not None:
                await self._announce_new_tools(ctx)
            return {
                "status": result["status"],
                "execution_mode": result["execution_mode"],
                "tool_name": skill.tool_name if skill else None,
                "loaded": skill is not None and self.is_live(skill.tool_name),
                "error_feedback": result["error_feedback"],
            }

        self.mcp.tool(
            list_forged_skills,
            name="list_forged_skills",
            description="List all forged skills in the registry and whether each is live.",
        )
        self.mcp.tool(
            forge_and_register_tool,
            name="forge_and_register_tool",
            description="Synthesize a new tool for a task description and hot-load it live.",
        )

    async def _announce_new_tools(self, ctx: Context) -> None:
        """Tell connected MCP clients to fetch the list of tools again."""
        await self.mcp.notify_tools_changed()  # clients that speak the newest MCP version
        await ctx.send_notification(mcp_types.ToolListChangedNotification())  # all the others


def _full_description(record: SkillRecord, function: str) -> str:
    """The one-sentence summary plus the main function's docstring, which explains the arguments."""
    main = next(node for node in ast.parse(record.source_code).body if getattr(node, "name", None) == function)
    text = "\n\n".join(filter(None, [record.description, ast.get_docstring(main)]))
    return text.encode("utf-8", errors="replace").decode()  # half an emoji would crash the MCP server


def default_server() -> SkillForgeMCPServer:
    """The server as the dashboard and MCP clients start it, before its saved tools are loaded."""
    if ARCHITECT_MODE == "offline":
        from benchmarks.dry_run_architect import DryRunArchitect

        # Separate memory so offline-built skills never mix with live Gemini ones.
        return SkillForgeMCPServer(SkillRegistry("qdrant_storage_offline"), architect=DryRunArchitect())
    if ARCHITECT_MODE == "gemini":
        return SkillForgeMCPServer(SkillRegistry())
    raise ValueError(f"SKILL_FORGE_ARCHITECT must be 'gemini' or 'offline', not '{ARCHITECT_MODE}'")


if __name__ == "__main__":
    _server = default_server()
    _server.sync_from_registry()
    _server.mcp.run()
