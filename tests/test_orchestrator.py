import os
import uuid
from unittest.mock import Mock

import pytest

from orchestrator.graph import run_skill_forge
from orchestrator.tool_architect import HopelessError, SynthesizedToolBundle, ToolArchitect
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

def add_numbers(a: int, b: int) -> int:
    return a + b
"""

BUGGY_TOOL_CODE = """
def add_numbers(a: int, b: int) -> int:
    return a - b
"""

BUGGY_TEST_CODE = """
from synthesized_tool import add_numbers

def test_add_numbers():
    assert add_numbers(2, 3) == 5
"""

ICS_DESCRIPTION = (
    "Parses an .ics calendar file and extracts a list of events with "
    "start time, end time, and title"
)
ICS_QUERY = "read an ics file and pull out the calendar events with their times"


class FakeArchitect:
    def __init__(self, bundles_by_attempt: dict):
        self.bundles_by_attempt = bundles_by_attempt
        self.calls = []

    def synthesize(self, task_description, attempt=1, prior_code=None, error_feedback=None):
        self.calls.append(
            {
                "task_description": task_description,
                "attempt": attempt,
                "prior_code": prior_code,
                "error_feedback": error_feedback,
            }
        )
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


def test_warm_start_shortcut_skips_synthesis_pipeline():
    registry = SkillRegistry(storage_path=":memory:")
    registry.register_skill(_make_record("parse_ics_events", ICS_DESCRIPTION, VALID_TOOL_CODE))
    architect = FakeArchitect({})

    result = run_skill_forge(
        ICS_QUERY, registry=registry, architect=architect, thread_id="warm-start"
    )

    assert result["execution_mode"] == "warm_start"
    assert result["status"] == "succeeded"
    assert result["matched_skill"].tool_name == "parse_ics_events"
    assert result["bundle"] is None
    assert architect.calls == []


def test_cold_start_happy_path_registers_unapproved_skill():
    registry = SkillRegistry(storage_path=":memory:")
    architect = FakeArchitect({1: _bundle("add_numbers", VALID_TOOL_CODE, VALID_TEST_CODE)})

    result = run_skill_forge(
        "add two integers together", registry=registry, architect=architect, thread_id="cold-start"
    )

    assert result["status"] == "succeeded"
    assert result["execution_mode"] == "cold_start"
    assert result["registered_skill"] is not None
    assert result["registered_skill"].approved is False
    assert result["registered_skill"].tool_name == "add_numbers"
    assert len(architect.calls) == 1
    assert architect.calls[0]["attempt"] == 1
    assert architect.calls[0]["error_feedback"] is None

    assert any(s.tool_name == "add_numbers" for s in registry.list_skills())
    assert_no_leftover_containers()


def test_ast_gate_retry_heals_to_attempt_two():
    registry = SkillRegistry(storage_path=":memory:")
    architect = FakeArchitect(
        {
            1: _bundle("add_numbers", UNSAFE_TOOL_CODE, "def test_placeholder():\n    pass\n"),
            2: _bundle("add_numbers", VALID_TOOL_CODE, VALID_TEST_CODE),
        }
    )

    result = run_skill_forge(
        "add two integers together", registry=registry, architect=architect, thread_id="ast-retry"
    )

    assert result["status"] == "succeeded"
    assert len(architect.calls) == 2
    assert architect.calls[0]["attempt"] == 1
    assert architect.calls[1]["attempt"] == 2
    assert architect.calls[1]["prior_code"] == UNSAFE_TOOL_CODE
    assert "disallowed_import" in architect.calls[1]["error_feedback"]
    assert_no_leftover_containers()


def test_sandbox_retry_heals_to_attempt_two():
    registry = SkillRegistry(storage_path=":memory:")
    architect = FakeArchitect(
        {
            1: _bundle("add_numbers", BUGGY_TOOL_CODE, BUGGY_TEST_CODE),
            2: _bundle("add_numbers", VALID_TOOL_CODE, VALID_TEST_CODE),
        }
    )

    result = run_skill_forge(
        "add two integers together",
        registry=registry,
        architect=architect,
        thread_id="sandbox-retry",
    )

    assert result["status"] == "succeeded"
    assert len(architect.calls) == 2
    assert architect.calls[1]["attempt"] == 2
    assert architect.calls[1]["prior_code"] == BUGGY_TOOL_CODE
    assert "assert" in architect.calls[1]["error_feedback"].lower()
    assert_no_leftover_containers()


class FlakyArchitect:
    """Raises on specific attempts to simulate a transient provider failure
    (rate limit, server overload, malformed response) - discovered for real
    against the live Gemini API, where synthesize_node originally had no
    exception handling at all and a single 503 crashed the whole run."""

    def __init__(self, bundles_by_attempt: dict, fail_on_attempts: set):
        self.bundles_by_attempt = bundles_by_attempt
        self.fail_on_attempts = fail_on_attempts
        self.calls = []

    def synthesize(self, task_description, attempt=1, prior_code=None, error_feedback=None):
        self.calls.append({"attempt": attempt, "error_feedback": error_feedback})
        if attempt in self.fail_on_attempts:
            raise RuntimeError("503 UNAVAILABLE: simulated transient provider error")
        return self.bundles_by_attempt[attempt]


def test_synthesize_exception_retry_heals_to_attempt_two():
    registry = SkillRegistry(storage_path=":memory:")
    architect = FlakyArchitect(
        {2: _bundle("add_numbers", VALID_TOOL_CODE, VALID_TEST_CODE)},
        fail_on_attempts={1},
    )

    result = run_skill_forge(
        "add two integers together",
        registry=registry,
        architect=architect,
        thread_id="synthesize-exception-retry",
    )

    assert result["status"] == "succeeded"
    assert len(architect.calls) == 2
    assert architect.calls[0]["attempt"] == 1
    assert architect.calls[1]["attempt"] == 2
    # The outage says nothing about the code, so it must not be shown to the LLM as feedback.
    assert architect.calls[1]["error_feedback"] is None
    assert_no_leftover_containers()


def test_synthesize_exception_on_every_attempt_terminates_as_failed():
    registry = SkillRegistry(storage_path=":memory:")
    architect = FlakyArchitect({}, fail_on_attempts={1, 2, 3})

    result = run_skill_forge(
        "add two integers together",
        registry=registry,
        architect=architect,
        max_attempts=3,
        thread_id="synthesize-exception-exhausted",
    )

    assert result["status"] == "failed"
    assert len(architect.calls) == 3
    assert result["registered_skill"] is None


def test_an_error_that_another_attempt_cannot_fix_ends_the_run_at_once():
    architect = Mock()
    architect.synthesize.side_effect = HopelessError("Google does not accept the API key.")
    result = run_skill_forge("add two integers", registry=SkillRegistry(":memory:"), architect=architect)
    assert (result["status"], result["attempt"]) == ("failed", 1)
    assert "does not accept the API key" in result["error_feedback"]
    architect.synthesize.assert_called_once()


def test_max_attempts_exhausted_terminates_as_failed():
    registry = SkillRegistry(storage_path=":memory:")
    architect = FakeArchitect(
        {
            1: _bundle("add_numbers", UNSAFE_TOOL_CODE, "x"),
            2: _bundle("add_numbers", UNSAFE_TOOL_CODE, "x"),
            3: _bundle("add_numbers", UNSAFE_TOOL_CODE, "x"),
        }
    )

    result = run_skill_forge(
        "add two integers together",
        registry=registry,
        architect=architect,
        max_attempts=3,
        thread_id="max-attempts",
    )

    assert result["status"] == "failed"
    assert len(architect.calls) == 3
    assert [c["attempt"] for c in architect.calls] == [1, 2, 3]
    assert result["registered_skill"] is None
    assert registry.list_skills() == []


_api_key = os.getenv("GOOGLE_API_KEY", "")


@pytest.mark.integration
@pytest.mark.skipif(
    not _api_key or _api_key == "your_api_key_here",
    reason="GOOGLE_API_KEY not set in .env — skipping live orchestrator integration test",
)
def test_run_skill_forge_end_to_end_live():
    registry = SkillRegistry(storage_path=":memory:")
    architect = ToolArchitect()

    result = run_skill_forge(
        "Parse an ISO-8601 duration string (e.g. 'P3DT4H5M') and return the total "
        "number of seconds it represents as an integer.",
        registry=registry,
        architect=architect,
        thread_id="live-e2e",
    )

    assert result["status"] == "succeeded"
    assert result["registered_skill"] is not None
    assert result["registered_skill"].approved is False
    assert_no_leftover_containers()
