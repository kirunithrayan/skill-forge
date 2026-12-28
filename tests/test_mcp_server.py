import asyncio
import uuid

import pytest
from fastmcp import Client

from benchmarks.dry_run_architect import DryRunArchitect
from mcp_server import server as server_module
from mcp_server.server import SkillForgeMCPServer
from orchestrator.tool_architect import SynthesizedToolBundle, ToolArchitect
from skill_registry.memory import SkillRecord, SkillRegistry
from tests.helpers import assert_no_leftover_containers

VALID_TOOL_CODE = """
def add_numbers(a: int, b: int) -> int:
    return a + b
"""

VALID_TEST_CODE = """
from synthesized_tool import add_numbers

def test_add_numbers():
    assert add_numbers(2, 3) == 5
"""

UNSAFE_TOOL_CODE = """
import os

def danger() -> str:
    return os.getcwd()
"""


class FakeArchitect:
    def __init__(self, bundles_by_attempt: dict):
        self.bundles_by_attempt = bundles_by_attempt
        self.calls = []

    def synthesize(self, task_description, attempt=1, prior_code=None, error_feedback=None):
        self.calls.append({"attempt": attempt, "error_feedback": error_feedback})
        return self.bundles_by_attempt[attempt]


def _bundle(tool_name: str, tool_code: str, test_code: str) -> SynthesizedToolBundle:
    return SynthesizedToolBundle(
        tool_name=tool_name,
        description=f"{tool_name} test fixture",
        tool_code=tool_code,
        test_code=test_code,
    )


def _make_record(tool_name: str, description: str, source_code: str, **overrides) -> SkillRecord:
    defaults = dict(
        skill_id=str(uuid.uuid4()),
        tool_name=tool_name,
        description=description,
        source_code=source_code,
        file_path=f"synthesized_tools/{tool_name}.py",
        capability_lease="pure_compute",
    )
    defaults.update(overrides)
    return SkillRecord(**defaults)


def test_hot_load_and_invoke_live_skill():
    registry = SkillRegistry(storage_path=":memory:")
    server = SkillForgeMCPServer(registry)

    loaded_name = server.hot_load_skill(
        _make_record("add_numbers", "Adds two integers", VALID_TOOL_CODE)
    )
    assert loaded_name == "add_numbers"

    async def _check():
        async with Client(server.mcp) as client:
            tools = await client.list_tools()
            assert any(t.name == "add_numbers" for t in tools)
            result = await client.call_tool("add_numbers", {"a": 2, "b": 3})
            assert result.data == 5

    asyncio.run(_check())


def test_hot_reload_overwrite_without_restart():
    registry = SkillRegistry(storage_path=":memory:")
    server = SkillForgeMCPServer(registry)

    v1_code = "def scaler(x: int) -> int:\n    return x + 1\n"
    v2_code = "def scaler(x: int) -> int:\n    return x * 10\n"

    server.hot_load_skill(_make_record("scaler", "v1", v1_code))

    async def _check_v1():
        async with Client(server.mcp) as client:
            result = await client.call_tool("scaler", {"x": 5})
            assert result.data == 6

    asyncio.run(_check_v1())

    server.hot_load_skill(_make_record("scaler", "v2", v2_code))

    async def _check_v2():
        async with Client(server.mcp) as client:
            tools = await client.list_tools()
            matching = [t for t in tools if t.name == "scaler"]
            assert len(matching) == 1
            result = await client.call_tool("scaler", {"x": 5})
            assert result.data == 50

    asyncio.run(_check_v2())


def test_unload_skill_removes_from_live_server():
    registry = SkillRegistry(storage_path=":memory:")
    server = SkillForgeMCPServer(registry)
    server.hot_load_skill(_make_record("add_numbers", "Adds two integers", VALID_TOOL_CODE))

    assert server.unload_skill("add_numbers") is True

    async def _check():
        async with Client(server.mcp) as client:
            tools = await client.list_tools()
            assert not any(t.name == "add_numbers" for t in tools)

    asyncio.run(_check())

    assert server.unload_skill("add_numbers") is False


def test_hot_load_rejects_unsafe_code():
    registry = SkillRegistry(storage_path=":memory:")
    server = SkillForgeMCPServer(registry)
    unsafe_record = _make_record("danger", "unsafe tool", UNSAFE_TOOL_CODE)

    with pytest.raises(ValueError):
        server.hot_load_skill(unsafe_record)

    async def _check():
        async with Client(server.mcp) as client:
            tools = await client.list_tools()
            assert not any(t.name == "danger" for t in tools)

    asyncio.run(_check())


def test_forge_and_register_tool_meta_tool_end_to_end():
    registry = SkillRegistry(storage_path=":memory:")
    architect = FakeArchitect({1: _bundle("add_numbers", VALID_TOOL_CODE, VALID_TEST_CODE)})
    server = SkillForgeMCPServer(registry, architect=architect)

    async def _check():
        async with Client(server.mcp) as client:
            forge_result = await client.call_tool(
                "forge_and_register_tool", {"task_description": "add two integers together"}
            )
            data = forge_result.data
            assert data["status"] == "succeeded"
            assert data["tool_name"] == "add_numbers"
            assert data["loaded"] is True

            call_result = await client.call_tool("add_numbers", {"a": 4, "b": 5})
            assert call_result.data == 9

    asyncio.run(_check())
    assert_no_leftover_containers()


@pytest.mark.parametrize("mode, architect, memory", [
    ("gemini", ToolArchitect, "qdrant_storage"),
    ("offline", DryRunArchitect, "qdrant_storage_offline"),
])
def test_each_mode_has_its_own_architect_and_memory(monkeypatch, mode, architect, memory):
    opened = []
    monkeypatch.setattr(server_module, "ARCHITECT_MODE", mode)
    monkeypatch.setattr(server_module, "SkillRegistry", lambda *path: opened.append(path) or SkillRegistry(":memory:"))
    monkeypatch.setenv("GOOGLE_API_KEY", "dummy")
    assert isinstance(server_module.default_server().architect, architect)
    assert (opened[0] or ("qdrant_storage",)) == (memory,)


def test_a_misspelled_mode_is_refused(monkeypatch):
    monkeypatch.setattr(server_module, "ARCHITECT_MODE", "ofline")
    with pytest.raises(ValueError, match="'gemini' or 'offline'"):
        server_module.default_server()
