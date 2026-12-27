"""Dynamic hot-reload FastMCP server for Skill Forge.

Wraps a FastMCP instance so verified skills from the SkillRegistry can be
loaded, swapped, and unloaded on a live server with zero restarts. Every
skill is re-validated through the Phase 1 AST security gate immediately
before import, so untrusted source code can never reach importlib even
if it somehow slipped past validation earlier in the pipeline. Two more
layers back the gate up: the module runs with restricted builtins (see
`_tool_builtins`) and is watched while it runs (see `runtime_guard.py`).
"""

import builtins
import functools
import importlib.util
import inspect
import logging
import sys
import threading
from pathlib import Path
from types import ModuleType
from typing import Callable

from fastmcp import FastMCP
from fastmcp.tools import Tool

from mcp_server.runtime_guard import LEASE_KEY, loading_tool
from orchestrator.graph import OrchestratorState, build_skill_forge_graph, new_run, run_config
from orchestrator.tool_architect import ToolArchitect
from security_gate.ast_validator import (
    ALLOWED_IMPORTS,
    ALLOWED_SUBMODULES,
    BLOCKED_CALLS,
    BLOCKED_NAMES,
    CapabilityLease,
    check_tool,
    find_entrypoint,
)
from skill_registry.memory import PROJECT_ROOT, SkillRecord, SkillRegistry, write_tool_file

logger = logging.getLogger(__name__)


def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    """The import function forged tools get: allowlisted modules only."""
    # C code imports helpers through this hook as well (datetime.strptime loads
    # _strptime). It passes a list here; an import statement passes a tuple or None.
    needed_by_python_itself = isinstance(fromlist, list)
    if not needed_by_python_itself and (level or name not in ALLOWED_IMPORTS | ALLOWED_SUBMODULES):
        raise ImportError(f"a forged tool may not import '{name}'")
    return builtins.__import__(name, globals, locals, fromlist, level)


def _tool_builtins(lease: CapabilityLease) -> dict:
    """Python's builtins without the ones the security gate forbids.

    Should code get past the gate, eval, exec, open and free imports are still missing.
    """
    allowed = {
        name: value for name, value in vars(builtins).items()
        if not name.startswith("__") and name not in BLOCKED_NAMES | BLOCKED_CALLS
    }
    allowed[LEASE_KEY] = lease  # how the runtime guard recognises code of a forged tool
    allowed["__build_class__"] = builtins.__build_class__  # what a class statement calls
    allowed["__import__"] = _guarded_import
    # stdout carries the MCP protocol; a stray print() there would corrupt it.
    allowed["print"] = lambda *args, **kwargs: print(*args, **{"file": sys.stderr, **kwargs})
    return allowed


class SkillForgeMCPServer:
    def __init__(
        self,
        registry: SkillRegistry,
        architect: ToolArchitect | None = None,
        tools_dir: Path | str = "synthesized_tools",
    ) -> None:
        self.mcp = FastMCP("SkillForge")
        self.registry = registry
        self.architect = architect or ToolArchitect()
        self.tools_dir = PROJECT_ROOT / tools_dir
        self.tools_dir.mkdir(parents=True, exist_ok=True)
        self._loaded: dict[str, SkillRecord] = {}
        self._lock = threading.RLock()

        self._register_meta_tools()

    # --- Live tools ---

    def hot_load_skill(self, record: SkillRecord) -> str:
        """Put a skill on the live server, replacing any version already there.

        If anything goes wrong this raises and the previous version stays live.
        """
        validation = check_tool(record.tool_name, record.source_code)
        if not validation.is_valid:
            violations = "; ".join(f"{v.rule}: {v.detail}" for v in validation.violations)
            raise ValueError(f"Refusing to hot-load unsafe skill '{record.tool_name}': {violations}")

        with self._lock:
            tool = self._build_tool(record, validation.capability_lease)
            self.unload_skill(record.tool_name)
            self.mcp.local_provider.add_tool(tool)
            self._loaded[record.tool_name] = record
        return record.tool_name

    def _build_tool(self, record: SkillRecord, lease: CapabilityLease) -> Tool:
        """Run the skill's module and wrap its main function for FastMCP."""
        module_path = self.tools_dir / f"{record.tool_name}.py"
        module_name = f"synthesized_tools.{record.tool_name}"
        module = importlib.util.module_from_spec(
            importlib.util.spec_from_file_location(module_name, module_path)
        )
        module.__dict__["__builtins__"] = _tool_builtins(lease)
        # Run exactly the text that was validated. Importing the file instead could
        # pick up stale bytecode or an edit made to it after the check.
        code = compile(record.source_code, str(module_path), "exec")

        previous: ModuleType | None = sys.modules.get(module_name)
        sys.modules[module_name] = module
        try:
            with loading_tool(lease):
                exec(code, module.__dict__)
                fn = getattr(module, find_entrypoint(record.tool_name, record.source_code))
                if not inspect.isfunction(fn):
                    fn = _as_function(fn)
                tool = Tool.from_function(fn, name=record.tool_name, description=record.description)
        except BaseException:
            if previous is None:
                del sys.modules[module_name]
            else:
                sys.modules[module_name] = previous
            raise

        write_tool_file(module_path, record.source_code)
        return tool

    def unload_skill(self, tool_name: str) -> bool:
        with self._lock:
            if tool_name not in self._loaded:
                return False
            self.mcp.local_provider.remove_tool(tool_name)
            del self._loaded[tool_name]
        return True

    def is_live(self, tool_name: str) -> bool:
        return tool_name in self._loaded

    def sync_from_registry(self, approved_only: bool = False) -> list[str]:
        """Load every saved skill. One that cannot be loaded is skipped, not fatal."""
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
        """Hot-load a new skill, then save it: one that cannot go live is never saved."""
        self.hot_load_skill(record)
        try:
            self.registry.register_skill(record)
        except Exception:
            self.unload_skill(record.tool_name)
            raise

    def build_graph(self):
        """The forge pipeline, wired so that its register stage publishes to this server."""
        return build_skill_forge_graph(self.registry, self.architect, commit=self.commit_skill)

    def forge(self, task_description: str, force_new: bool = False, thread_id: str = "mcp") -> OrchestratorState:
        """Run the pipeline to the end and make sure the resulting skill is live."""
        result = self.build_graph().invoke(
            new_run(task_description, force_new=force_new), config=run_config(thread_id)
        )
        if result["matched_skill"] is not None:
            self.hot_load_skill(result["matched_skill"])
        return result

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

        def forge_and_register_tool(task_description: str, force_new: bool = False) -> dict:
            """Run the Skill Forge synthesis loop for a task and hot-load the result live.

            A saved tool that fits is reused; set force_new to build a new one anyway.
            """
            result = self.forge(task_description, force_new)
            skill = result["registered_skill"] or result["matched_skill"]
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


def _as_function(wrapped: Callable) -> Callable:
    """Turn e.g. the object that @lru_cache returns into a function FastMCP can inspect."""
    @functools.wraps(wrapped)
    def call(*args, **kwargs):
        return wrapped(*args, **kwargs)

    return call


if __name__ == "__main__":
    _server = SkillForgeMCPServer(SkillRegistry())
    _server.sync_from_registry()
    _server.mcp.run()
