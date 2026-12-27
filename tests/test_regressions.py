"""One test for each serious bug found in the December 2026 bug hunt. None needs Docker."""

import asyncio
import uuid

import pytest
from fastmcp import Client

from docker_sandbox.runner import SandboxExecutionResult
from mcp_server.server import SkillForgeMCPServer, _tool_builtins
from orchestrator.graph import run_skill_forge
from orchestrator.tool_architect import SynthesizedToolBundle
from skill_registry.memory import SkillRecord, SkillRegistry

STAR_ARGS_TOOL = "def add_all(*numbers: float) -> float:\n    return sum(numbers)\n"


def _record(tool_name: str, source_code: str, description: str = "A test tool") -> SkillRecord:
    return SkillRecord(
        skill_id=str(uuid.uuid4()), tool_name=tool_name, description=description,
        source_code=source_code, file_path=f"synthesized_tools/{tool_name}.py",
        capability_lease="pure_compute",
    )


def _calc(operator: str) -> SkillRecord:
    return _record("calc", f"def calc(x: int) -> int:\n    return x {operator} 5\n")


@pytest.fixture
def registry():
    return SkillRegistry(storage_path=":memory:")


@pytest.fixture
def server(registry, tmp_path):
    return SkillForgeMCPServer(registry, architect=object(), tools_dir=tmp_path)


def _call(server: SkillForgeMCPServer, tool_name: str, **arguments):
    async def call():
        async with Client(server.mcp) as client:
            return (await client.call_tool(tool_name, arguments)).data
    return asyncio.run(call())


def test_one_broken_saved_tool_does_not_stop_the_server_from_starting(registry, server):
    registry.register_skill(_record("add_all", STAR_ARGS_TOOL))
    registry.register_skill(_calc("+"))
    server.sync_from_registry()
    assert server.is_live("calc")
    assert not server.is_live("add_all")


def test_the_opposite_request_does_not_get_the_wrong_tool(registry):
    registry.register_skill(_record(
        "binary_to_decimal", "def binary_to_decimal(b: str) -> int:\n    return int(b, 2)\n",
        "Convert a binary string to a decimal integer",
    ))
    assert registry.lookup_skill("Convert a binary string to a decimal integer") is not None
    assert registry.lookup_skill("Convert a decimal integer to a binary string") is None


class EmiArchitect:
    """Answers like Gemini, whose description shares almost no words with the request."""

    def synthesize(self, *args, **kwargs):
        return SynthesizedToolBundle(
            tool_name="calculate_emi",
            description="Calculate the Equated Monthly Installment (EMI) for a loan given principal "
                        "amount, annual interest rate, and tenure in months.",
            tool_code="def calculate_emi(principal: float, rate: float, months: int) -> float:\n"
                      "    return principal * (1 + rate) / months\n",
            test_code="def test_nothing():\n    pass\n",
        )


def test_typing_the_same_request_twice_reuses_the_tool(registry, monkeypatch):
    passed = SandboxExecutionResult(
        passed=True, exit_code=0, stdout="", stderr="", duration_sec=0.1, timed_out=False
    )
    monkeypatch.setattr("orchestrator.graph.run_in_sandbox", lambda *args, **kwargs: passed)

    runs = [run_skill_forge("I need the emi for a loan", registry, EmiArchitect()) for _ in range(2)]

    assert [run["execution_mode"] for run in runs] == ["cold_start", "warm_start"]
    assert runs[1]["matched_skill"].tool_name == "calculate_emi"


def test_sorting_by_key_is_not_sorting_by_value(registry):
    registry.register_skill(_record(
        "sort_dictionary_by_value", "def sort_dictionary_by_value(d: dict) -> dict:\n    return d\n",
        "Sorts a dictionary by its values.",
    ))
    assert registry.lookup_skill("sort a dictionary by its values") is not None
    assert registry.lookup_skill("sort a dictionary by its keys") is None


def test_a_new_tool_does_not_overwrite_a_different_tool_with_the_same_name(registry):
    registry.register_skill(_record("convert", "def convert(s: str) -> str:\n    return s[::-1]\n", "Reverse a string"))
    assert registry.free_name("convert", "Convert a temperature from Celsius to Fahrenheit") == "convert_2"
    assert registry.free_name("convert", "Reverse a string") == "convert"


class UnsafeArchitect:
    """Always answers with code that the security gate refuses."""

    def __init__(self):
        self.calls = []

    def synthesize(self, task_description, attempt=1, prior_code=None, error_feedback=None):
        self.calls.append({"attempt": attempt, "prior_code": prior_code, "error_feedback": error_feedback})
        return SynthesizedToolBundle(
            tool_name="where_am_i", description="d", test_code="def test(): pass\n",
            tool_code="import os\ndef where_am_i() -> str:\n    return os.getcwd()\n",
        )


def test_a_failing_run_stops_at_attempt_3_of_3_and_shows_the_llm_its_own_code(registry):
    architect = UnsafeArchitect()
    result = run_skill_forge("tell me the folder", registry=registry, architect=architect, thread_id="unsafe")
    assert result["status"] == "failed"
    assert result["attempt"] == 3  # the dashboard used to show "Attempt 4/3"
    assert [call["attempt"] for call in architect.calls] == [1, 2, 3]
    assert "import os" in architect.calls[1]["prior_code"]
    assert "'os'" in architect.calls[1]["error_feedback"]
    assert registry.list_skills() == []


def test_reloading_a_tool_runs_the_new_code_at_once(server):
    server.hot_load_skill(_calc("+"))
    assert _call(server, "calc", x=10) == 15
    server.hot_load_skill(_calc("*"))  # same length, same second: Python's bytecode cache kept the old one
    assert _call(server, "calc", x=10) == 50


def test_a_broken_new_version_leaves_the_old_tool_working(server):
    server.hot_load_skill(_calc("+"))
    with pytest.raises(ValueError):
        server.hot_load_skill(_record("calc", STAR_ARGS_TOOL.replace("add_all", "calc")))
    assert _call(server, "calc", x=10) == 15


def test_a_tool_name_cannot_be_a_path(server, tmp_path):
    with pytest.raises(ValueError):
        server.hot_load_skill(_record("../victim", "def victim() -> int:\n    return 666\n"))
    assert not (tmp_path.parent / "victim.py").exists()


def test_a_loaded_tool_cannot_import_os_even_if_the_gate_missed_it():
    with pytest.raises(ImportError):
        _tool_builtins("pure_compute")["__import__"]("os", {}, {}, (), 0)
