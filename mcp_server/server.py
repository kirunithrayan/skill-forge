"""Dynamic hot-reload FastMCP server for Skill Forge.

Wraps a FastMCP instance so verified skills from the SkillRegistry can be
loaded, swapped, and unloaded on a live server with zero restarts. Every
skill is re-validated through the Phase 1 AST security gate immediately
before import, so untrusted source code can never reach importlib even
if it somehow slipped past validation earlier in the pipeline.
"""

import importlib.util
import sys
from pathlib import Path

from fastmcp import FastMCP

from orchestrator.graph import run_skill_forge
from orchestrator.tool_architect import ToolArchitect
from security_gate.ast_validator import validate_source
from skill_registry.memory import SkillRecord, SkillRegistry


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
        self.tools_dir = Path(tools_dir)
        self.tools_dir.mkdir(parents=True, exist_ok=True)
        self._loaded: dict[str, SkillRecord] = {}

        self._register_meta_tools()

    def hot_load_skill(self, record: SkillRecord) -> str:
        validation = validate_source(record.source_code)
        if not validation.is_valid:
            violations = "; ".join(f"{v.rule}: {v.detail}" for v in validation.violations)
            raise ValueError(
                f"Refusing to hot-load unsafe skill '{record.tool_name}': {violations}"
            )

        module_path = self.tools_dir / f"{record.tool_name}.py"
        module_path.write_text(record.source_code)

        module_name = f"synthesized_tools.{record.tool_name}"
        sys.modules.pop(module_name, None)

        spec = importlib.util.spec_from_file_location(module_name, module_path)
        if spec is None or spec.loader is None:
            raise ValueError(f"Could not load module for skill '{record.tool_name}'")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)

        fn = getattr(module, record.tool_name, None)
        if fn is None or not callable(fn):
            raise ValueError(
                f"Skill module for '{record.tool_name}' has no callable named '{record.tool_name}'"
            )

        if record.tool_name in self._loaded:
            self.mcp.local_provider.remove_tool(record.tool_name)

        self.mcp.tool(fn, name=record.tool_name, description=record.description)
        self._loaded[record.tool_name] = record
        return record.tool_name

    def unload_skill(self, tool_name: str) -> bool:
        if tool_name not in self._loaded:
            return False
        try:
            self.mcp.local_provider.remove_tool(tool_name)
        except KeyError:
            pass
        del self._loaded[tool_name]
        return True

    def is_live(self, tool_name: str) -> bool:
        return tool_name in self._loaded

    def sync_from_registry(self, approved_only: bool = False) -> list[str]:
        loaded = []
        for record in self.registry.list_skills():
            if approved_only and not record.approved:
                continue
            self.hot_load_skill(record)
            loaded.append(record.tool_name)
        return loaded

    def _register_meta_tools(self) -> None:
        def list_forged_skills() -> list[dict]:
            """List every skill persisted in the registry, with its live-load status."""
            return [
                {
                    "tool_name": s.tool_name,
                    "description": s.description,
                    "capability_lease": s.capability_lease,
                    "approved": s.approved,
                    "usage_count": s.usage_count,
                    "live": s.tool_name in self._loaded,
                }
                for s in self.registry.list_skills()
            ]

        def forge_and_register_tool(task_description: str) -> dict:
            """Run the Skill Forge synthesis loop for a task and hot-load the result live."""
            result = run_skill_forge(
                task_description, registry=self.registry, architect=self.architect
            )
            skill = result.get("registered_skill") or result.get("matched_skill")
            loaded = False
            if result["status"] == "succeeded" and skill is not None:
                self.hot_load_skill(skill)
                loaded = True
            return {
                "status": result["status"],
                "execution_mode": result["execution_mode"],
                "tool_name": skill.tool_name if skill else None,
                "loaded": loaded,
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


if __name__ == "__main__":
    _registry = SkillRegistry()
    _server = SkillForgeMCPServer(_registry)
    _server.sync_from_registry()
    _server.mcp.run()
