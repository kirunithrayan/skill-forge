"""Shared by the tests."""

import asyncio
import os
import uuid
from contextlib import closing

import docker
from fastmcp import Client

from docker_sandbox.runner import OWNER_LABEL, SandboxExecutionResult
from mcp_server.server import SkillForgeMCPServer
from orchestrator.tool_architect import NO_TOKENS, SynthesizedToolBundle
from skill_registry.memory import SkillRecord


def make_record(tool_name: str, source_code: str, description: str = "A test tool", **fields) -> SkillRecord:
    return SkillRecord(
        skill_id=str(uuid.uuid4()), tool_name=tool_name, description=description,
        source_code=source_code, file_path=f"synthesized_tools/{tool_name}.py",
        **{"capability_lease": "pure_compute", **fields},
    )


def make_bundle(tool_name: str, tool_code: str, description: str = "A test tool") -> SynthesizedToolBundle:
    return SynthesizedToolBundle(
        tool_name=tool_name, description=description, tool_code=tool_code, test_code="def test_it(): pass\n"
    )


class Architect:
    """Stands in for the LLM: gives the prepared answers one after the other, the last one again and again."""

    last_usage = NO_TOKENS

    def __init__(self, *answers: SynthesizedToolBundle):
        self.answers = answers
        self.calls = []

    def synthesize(self, task_description, attempt=1, prior_code=None, error_feedback=None):
        self.calls.append({"attempt": attempt, "prior_code": prior_code, "error_feedback": error_feedback})
        return self.answers[min(len(self.calls), len(self.answers)) - 1]


TESTS_PASSED = SandboxExecutionResult(
    passed=True, exit_code=0, stdout="1 passed", stderr="", duration_sec=0.1, timed_out=False
)


def pretend_docker(monkeypatch) -> None:
    """For tests about something else: every tool passes its tests and takes no arguments."""
    schema = {"type": "object", "properties": {}}
    monkeypatch.setattr("orchestrator.graph.run_in_sandbox", lambda *args, **kwargs: TESTS_PASSED)
    monkeypatch.setattr("mcp_server.server.describe_tool", lambda *args, **kwargs: (schema, schema))


def call(server: SkillForgeMCPServer, tool_name: str, **arguments):
    """Call a live tool the way an MCP client does."""
    async def connect_and_call():
        async with Client(server.mcp) as client:
            return (await client.call_tool(tool_name, arguments)).data

    return asyncio.run(connect_and_call())


def assert_no_leftover_containers() -> None:
    """The sandbox must never leave a container behind."""
    # Only the containers of this test process count: others may be running at the same
    # time, for example because the dashboard is forging a tool.
    mine = {"label": f"{OWNER_LABEL}={os.getpid()}"}
    with closing(docker.from_env()) as client:
        assert client.containers.list(all=True, filters=mine) == []
