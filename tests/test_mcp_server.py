import asyncio
import uuid

import docker
import pytest
from fastmcp import Client

from docker_sandbox.runner import SANDBOX_IMAGE
from mcp_server.server import SkillForgeMCPServer
from orchestrator.tool_architect import SynthesizedToolBundle
from skill_registry.memory import SkillRecord, SkillRegistry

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


def _assert_no_leftover_containers():
    client = docker.from_env()
    leftover = client.containers.list(all=True, filters={"ancestor": SANDBOX_IMAGE})
    assert leftover == []


def test_hot_load_and_invoke_live_skill(tmp_path):
    registry = SkillRegistry(storage_path=":memory:")
    server = SkillForgeMCPServer(registry, tools_dir=tmp_path)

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


def test_hot_reload_overwrite_without_restart(tmp_path):
    registry = SkillRegistry(storage_path=":memory:")
    server = SkillForgeMCPServer(registry, tools_dir=tmp_path)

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


def test_unload_skill_removes_from_live_server(tmp_path):
    registry = SkillRegistry(storage_path=":memory:")
    server = SkillForgeMCPServer(registry, tools_dir=tmp_path)
    server.hot_load_skill(_make_record("add_numbers", "Adds two integers", VALID_TOOL_CODE))

    assert server.unload_skill("add_numbers") is True

    async def _check():
        async with Client(server.mcp) as client:
            tools = await client.list_tools()
            assert not any(t.name == "add_numbers" for t in tools)

    asyncio.run(_check())

    assert server.unload_skill("add_numbers") is False


def test_hot_load_rejects_unsafe_code(tmp_path):
    registry = SkillRegistry(storage_path=":memory:")
    server = SkillForgeMCPServer(registry, tools_dir=tmp_path)
    unsafe_record = _make_record("danger", "unsafe tool", UNSAFE_TOOL_CODE)

    with pytest.raises(ValueError):
        server.hot_load_skill(unsafe_record)

    async def _check():
        async with Client(server.mcp) as client:
            tools = await client.list_tools()
            assert not any(t.name == "danger" for t in tools)

    asyncio.run(_check())


def test_forge_and_register_tool_meta_tool_end_to_end(tmp_path):
    registry = SkillRegistry(storage_path=":memory:")
    architect = FakeArchitect({1: _bundle("add_numbers", VALID_TOOL_CODE, VALID_TEST_CODE)})
    server = SkillForgeMCPServer(registry, architect=architect, tools_dir=tmp_path)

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
    _assert_no_leftover_containers()
