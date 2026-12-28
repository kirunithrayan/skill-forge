"""One test for each serious bug found in the December 2026 bug hunts."""

import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client

import skill_registry.memory as memory
from api.app import create_app
from docker_sandbox.runner import SandboxUnavailableError
from mcp_server.server import SkillForgeMCPServer
from orchestrator.graph import run_skill_forge
from skill_registry.memory import SkillRegistry
from tests.helpers import Architect, call, make_bundle, make_record, pretend_docker

STAR_ARGS_TOOL = "def add_all(*numbers: float) -> float:\n    return sum(numbers)\n"
UNSAFE_TOOL = "import os\ndef where_am_i() -> str:\n    return os.getcwd()\n"


def _calc(operator: str, **fields):
    return make_record("calc", f"def calc(x: int) -> int:\n    return x {operator} 5\n", "Calculate x", **fields)


@pytest.fixture
def registry():
    return SkillRegistry(storage_path=":memory:")


@pytest.fixture
def server(registry):
    return SkillForgeMCPServer(registry, architect=object())


# --- Finding the right tool again ----------------------------------------------


def test_the_opposite_request_does_not_get_the_wrong_tool(registry):
    registry.register_skill(make_record(
        "binary_to_decimal", "def binary_to_decimal(b: str) -> int:\n    return int(b, 2)\n",
        "Convert a binary string to a decimal integer",
    ))
    assert registry.lookup_skill("Convert a binary string to a decimal integer") is not None
    assert registry.lookup_skill("Convert a decimal integer to a binary string") is None


def test_typing_the_same_request_twice_reuses_the_tool(registry, monkeypatch):
    pretend_docker(monkeypatch)
    # Gemini's description shares almost no words with the request.
    emi = make_bundle(
        "calculate_emi", "def calculate_emi(principal: float, rate: float) -> float:\n    return principal * rate\n",
        "Calculate the Equated Monthly Installment (EMI) for a loan given principal amount, annual "
        "interest rate, and tenure in months.",
    )
    runs = [run_skill_forge(text, registry, Architect(emi)) for text in ("I need the emi for a loan", "i need the EMI for a loan.")]
    assert [run["execution_mode"] for run in runs] == ["cold_start", "warm_start"]
    assert runs[1]["matched_skill"].tool_name == "calculate_emi"


def test_sorting_by_key_is_not_sorting_by_value(registry):
    registry.register_skill(make_record(
        "sort_dictionary_by_value", "def sort_dictionary_by_value(d: dict) -> dict:\n    return d\n",
        "Sorts a dictionary by its values.",
    ))
    assert registry.lookup_skill("sort a dictionary by its values") is not None
    assert registry.lookup_skill("sort a dictionary by its keys") is None


def test_a_saved_tool_that_cannot_be_loaded_is_built_again(registry, monkeypatch):
    """Before, every request that matched it failed forever."""
    pretend_docker(monkeypatch)
    registry.register_skill(make_record("add_all", STAR_ARGS_TOOL, "Add numbers", request="add numbers"))
    server = SkillForgeMCPServer(registry, Architect(make_bundle("add_all", "def add_all(numbers: list) -> float:\n    return sum(numbers)\n")))
    result = server.forge("add numbers")
    assert (result["status"], result["execution_mode"]) == ("succeeded", "cold_start")
    assert [(skill.tool_name, skill.usage_count) for skill in registry.list_skills()] == [("add_all", 0)]
    assert server.forge("add numbers")["matched_skill"].usage_count == 1


# --- Naming and saving ------------------------------------------------------------


def test_a_tool_never_replaces_a_tool_with_another_job(registry, monkeypatch):
    pretend_docker(monkeypatch)
    # Two public functions: only the name tells which one is the tool, also after renaming it.
    code = "def convert(s: str) -> str:\n    return helper(s)\n\ndef helper(s: str) -> str:\n    return s\n"
    server = SkillForgeMCPServer(registry, Architect(make_bundle("convert", code, "Converts something.")))
    server.forge("reverse a string")
    registry.approve_skill("convert")
    result = server.forge("convert a temperature from celsius to fahrenheit")
    assert result["registered_skill"].tool_name == "convert_2"
    assert [(skill.tool_name, skill.function, skill.approved) for skill in registry.list_skills()] == [
        ("convert", "convert", True), ("convert_2", "convert", False),
    ]
    assert server.is_live("convert") and server.is_live("convert_2")


def test_a_rebuilt_tool_keeps_its_name_and_needs_a_new_approval(registry, monkeypatch):
    pretend_docker(monkeypatch)
    answers = [make_bundle(name, f"def {name}(s: str) -> str:\n    return s[::-1]\n") for name in ("reverse_text", "flip_string")]
    server = SkillForgeMCPServer(registry, Architect(*answers))
    server.forge("reverse a string")
    registry.approve_skill("reverse_text")
    server.forge("Reverse a string.", force_new=True)
    [skill] = registry.list_skills()
    assert (skill.tool_name, skill.function, skill.approved) == ("reverse_text", "flip_string", False)
    assert server.is_live("reverse_text")


def test_two_runs_at_the_same_time_do_not_take_the_same_name(registry, monkeypatch):
    pretend_docker(monkeypatch)
    both_built = threading.Barrier(2, timeout=10)

    class SlowArchitect(Architect):
        def synthesize(self, *args, **kwargs):
            both_built.wait()
            return super().synthesize(*args, **kwargs)

    architect = SlowArchitect(make_bundle("convert", "def convert(s: str) -> str:\n    return s\n", "Converts something."))
    server = SkillForgeMCPServer(registry, architect)
    runs = [threading.Thread(target=server.forge, args=(text,)) for text in ("reverse a string", "convert miles to kilometers")]
    for run in runs:
        run.start()
    for run in runs:
        run.join()
    assert [skill.tool_name for skill in registry.list_skills()] == ["convert", "convert_2"]


def test_if_a_tool_cannot_be_saved_the_old_version_stays_and_the_run_ends(registry, monkeypatch):
    pretend_docker(monkeypatch)
    architect = Architect(make_bundle("calc", "def calc(x: int) -> int:\n    return x - 5\n"))
    server = SkillForgeMCPServer(registry, architect)
    old = _calc("+", request="calculate x")
    server.commit_skill(old)

    def disk_full(record):
        raise OSError("No space left on device")

    monkeypatch.setattr(registry, "register_skill", disk_full)
    result = server.forge("calculate x", force_new=True)
    assert result["status"] == "failed" and "No space left" in result["error_feedback"]
    assert len(architect.calls) == 1  # new code cannot fix a full disk
    assert server._live["calc"].skill_id == old.skill_id


def test_tools_that_do_the_same_job_are_merged_at_the_next_start(registry, server, monkeypatch):
    pretend_docker(monkeypatch)
    code = "def {}(s: str) -> str:\n    return s[::-1]\n"
    registry.register_skill(make_record("reverse_string", code.format("reverse_string"), "Reverses a string.", usage_count=3))
    registry.register_skill(make_record("reverse_text", code.format("reverse_text"), "Reverses a given text string."))
    registry.register_skill(make_record("count_letters", code.format("count_letters"), "Counts the letters in a string."))
    assert server.sync_from_registry() == ["count_letters", "reverse_string"]


def test_a_tool_the_user_insisted_on_is_never_merged_or_replaced(registry, monkeypatch):
    """Whoever clicks "Build a new tool instead" says that the saved tool does not fit."""
    pretend_docker(monkeypatch)
    bundle = make_bundle("reverse_text", "def reverse_text(s: str) -> str:\n    return s[::-1]\n", "Reverses a text.")
    server = SkillForgeMCPServer(registry, Architect(bundle))
    server.forge("reverse a string")
    assert server.forge("reverse a text")["execution_mode"] == "warm_start"
    server.forge("reverse a text", force_new=True)
    assert server.sync_from_registry() == ["reverse_text", "reverse_text_2"]  # what the next start does
    assert server.forge("reverse a text")["matched_skill"].tool_name == "reverse_text_2"


def test_a_full_disk_does_not_delete_the_old_version(registry, monkeypatch):
    old = _calc("+")
    registry.register_skill(old)

    def disk_full(**kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(registry._client, "upsert", disk_full)
    with pytest.raises(OSError):
        registry.register_skill(_calc("-"))
    assert registry.get_skill("calc").skill_id == old.skill_id


# --- Failures that must not spread --------------------------------------------------


def test_one_broken_saved_tool_does_not_stop_the_server_from_starting(registry, server, monkeypatch):
    pretend_docker(monkeypatch)
    registry.register_skill(make_record("add_all", STAR_ARGS_TOOL, "Add numbers"))
    registry.register_skill(_calc("+"))
    damaged = _calc("+").model_copy(update={"tool_name": "damaged", "skill_id": "00000000-0000-0000-0000-000000000001"})
    registry.register_skill(damaged)
    registry._client.delete_payload(memory.COLLECTION_NAME, keys=["source_code"], points=[damaged.skill_id])
    assert server.sync_from_registry() == ["calc"]


def test_a_failing_run_stops_at_attempt_3_of_3_and_shows_the_llm_its_own_code(registry):
    architect = Architect(make_bundle("where_am_i", UNSAFE_TOOL))
    result = run_skill_forge("tell me the folder", registry=registry, architect=architect, thread_id="unsafe")
    assert result["status"] == "failed"
    assert result["attempt"] == 3  # the dashboard used to show "Attempt 4/3"
    assert [call["attempt"] for call in architect.calls] == [1, 2, 3]
    assert "import os" in architect.calls[1]["prior_code"]
    assert "'os'" in architect.calls[1]["error_feedback"]
    assert registry.list_skills() == []


def test_a_missing_docker_ends_the_run_at_once(registry, monkeypatch):
    def no_docker(*args, **kwargs):
        raise SandboxUnavailableError("Cannot reach Docker")

    monkeypatch.setattr("orchestrator.graph.run_in_sandbox", no_docker)
    architect = Architect(make_bundle("calc", "def calc(x: int) -> int:\n    return x\n"))
    result = run_skill_forge("calculate x", registry=registry, architect=architect)
    assert (result["status"], result["error_feedback"]) == ("failed", "Cannot reach Docker")
    assert len(architect.calls) == 1  # new code cannot fix a missing Docker


def test_a_tool_name_cannot_be_a_path(server, registry):
    victim = make_record("../victim", "def victim() -> int:\n    return 666\n")
    with pytest.raises(ValueError):
        server.hot_load_skill(victim)
    with pytest.raises(ValueError):
        registry.register_skill(victim)


def test_the_memory_does_not_depend_on_the_folder_a_program_is_started_in(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "PROJECT_ROOT", tmp_path / "project")
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    registry = SkillRegistry("saved_skills", tools_dir="tool_files")
    registry.register_skill(_calc("+"))
    assert (tmp_path / "project" / "saved_skills").is_dir()
    assert "return x + 5" in (tmp_path / "project" / "tool_files" / "calc.py").read_text()
    assert list((tmp_path / "elsewhere").iterdir()) == []

    with pytest.raises(RuntimeError, match="in use by another Skill Forge process"):
        SkillRegistry("saved_skills", tools_dir="tool_files")


# --- The live server ------------------------------------------------------------------


def test_reloading_a_tool_runs_the_new_code_at_once(server):
    server.hot_load_skill(_calc("+"))
    assert call(server, "calc", x=10) == 15
    server.hot_load_skill(_calc("*"))
    assert call(server, "calc", x=10) == 50


def test_a_broken_new_version_leaves_the_old_tool_working(server):
    server.hot_load_skill(_calc("+"))
    # The gate has nothing against this one, but no client can send a function.
    unusable = make_record("calc", "from typing import Callable\ndef calc(x: Callable) -> int:\n    return x()\n")
    with pytest.raises(ValueError, match="JsonSchema"):
        server.hot_load_skill(unusable)
    assert call(server, "calc", x=10) == 15


@pytest.mark.parametrize("protocol", ["auto", "legacy"])
def test_connected_clients_are_told_about_a_new_tool(registry, monkeypatch, protocol):
    pretend_docker(monkeypatch)
    server = SkillForgeMCPServer(registry, Architect(make_bundle("calc", "def calc() -> int:\n    return 5\n")))
    messages = []

    async def remember(message):
        messages.append(type(getattr(message, "root", message)).__name__)

    async def main():
        async with Client(server.mcp, mode=protocol, message_handler=remember) as client:
            await client.call_tool("forge_and_register_tool", {"task_description": "calculate x"})
            await asyncio.sleep(0.2)
            assert "ToolListChangedNotification" in messages
            assert "calc" in [tool.name for tool in await client.list_tools()]
            with pytest.raises(Exception, match="at least 1 character"):
                await client.call_tool("forge_and_register_tool", {"task_description": "  "})

    asyncio.run(main())


# --- The web API -------------------------------------------------------------------------


def test_an_approval_counts_for_the_code_that_was_read(server, registry, monkeypatch):
    pretend_docker(monkeypatch)
    web = TestClient(create_app(server))
    server.commit_skill(_calc("+"))
    [read] = web.get("/api/skills").json()
    server.commit_skill(_calc("-"))  # rebuilt while somebody was reading

    answer = web.post("/api/skills/calc/approve", params={"skill_id": read["skill_id"]})
    assert answer.status_code == 409 and "was rebuilt" in answer.json()["detail"]
    [current] = web.get("/api/skills").json()
    assert current["approved"] is False
    assert web.post("/api/skills/calc/approve", params={"skill_id": current["skill_id"]}).json()["approved"] is True


def test_a_saved_tool_with_an_unusable_schema_is_described_again(registry, server, monkeypatch):
    """Otherwise a client would refuse the whole list of tools."""
    pretend_docker(monkeypatch)
    registry.register_skill(_calc("+", parameters={"type": "array"}, output_schema={"type": "object"}))
    server.sync_from_registry()
    assert server._live["calc"].parameters["type"] == "object"


def test_half_an_emoji_in_a_docstring_reaches_no_client(server, monkeypatch):
    """It cannot be sent as UTF-8, so the MCP server would end with an error."""
    pretend_docker(monkeypatch)
    source = 'def smile() -> str:\n    """Return \\ud83d"""\n    return "x"\n'
    server.hot_load_skill(make_record("smile", source))

    async def description() -> str:
        async with Client(server.mcp) as client:
            return next(tool.description for tool in await client.list_tools() if tool.name == "smile")

    assert asyncio.run(description()).encode().endswith(b"Return ?")


def test_a_refused_approval_does_not_put_the_tool_online(server, registry, monkeypatch):
    pretend_docker(monkeypatch)
    server.commit_skill(_calc("+"))
    server.unload_skill("calc")
    answer = TestClient(create_app(server)).post("/api/skills/calc/approve", params={"skill_id": "an older version"})
    assert answer.status_code == 409
    assert not server.is_live("calc")


def test_a_rebuild_has_to_wait_until_the_approval_is_done(server, registry, monkeypatch):
    pretend_docker(monkeypatch)
    server.commit_skill(_calc("+"))
    new = _calc("-")
    rebuild = threading.Thread(target=server.commit_skill, args=(new,))
    load = server.hot_load_skill

    def load_while_somebody_rebuilds(record):
        rebuild.start()
        rebuild.join(timeout=0.5)  # must not get in between
        return load(record)

    monkeypatch.setattr(server, "hot_load_skill", load_while_somebody_rebuilds)
    TestClient(create_app(server)).post("/api/skills/calc/approve")
    rebuild.join(timeout=10)
    assert server._live["calc"].skill_id == registry.get_skill("calc").skill_id == new.skill_id
    assert registry.get_skill("calc").approved is False  # nobody has read the new version


def test_a_tool_that_cannot_be_loaded_cannot_be_approved(server, registry):
    registry.register_skill(make_record("add_all", STAR_ARGS_TOOL))
    answer = TestClient(create_app(server)).post("/api/skills/add_all/approve")
    assert answer.status_code == 409 and "cannot be loaded" in answer.json()["detail"]
    assert registry.get_skill("add_all").approved is False


def test_the_dashboard_sees_every_step_of_a_run(registry, monkeypatch):
    pretend_docker(monkeypatch)
    server = SkillForgeMCPServer(registry, Architect(make_bundle("calc", UNSAFE_TOOL), make_bundle("calc", "def calc() -> int:\n    return 5\n")))
    web = TestClient(create_app(server))
    text = web.post("/api/forge/stream", json={"task_description": " calculate x "}).text
    events = [json.loads(line.removeprefix("data: ")) for line in text.splitlines() if line.startswith("data: ")]
    steps = [(event["type"], event["node"], event["attempt"]) for event in events[:-1]]
    expected = [("lookup", 1), ("synthesize", 1), ("security_gate", 1), ("synthesize", 2), ("security_gate", 2), ("sandbox", 2), ("register", 2)]
    assert steps == [(kind, node, attempt) for node, attempt in expected for kind in ("stage_started", "stage")]
    assert "'os'" in events[5]["error_feedback"]  # why the first attempt failed
    done = events[-1]
    assert (done["type"], done["status"], done["tool_name"], done["attempt"], done["loaded"]) == ("done", "succeeded", "calc", 2, True)

    assert web.post("/api/forge/stream", json={"task_description": "   "}).status_code == 422
