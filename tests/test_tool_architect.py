import os
from unittest.mock import patch

import pytest

from docker_sandbox.runner import run_in_sandbox
from orchestrator.tool_architect import (
    HAIKU_MODEL,
    SONNET_MODEL,
    SynthesizedToolBundle,
    ToolArchitect,
)
from security_gate.ast_validator import validate_source

_DUMMY_BUNDLE = SynthesizedToolBundle(
    tool_name="dummy_tool",
    description="Returns a constant for testing.",
    tool_code="def dummy_tool() -> int:\n    return 1\n",
    test_code=(
        "from synthesized_tool import dummy_tool\n\n\n"
        "def test_dummy_tool():\n    assert dummy_tool() == 1\n"
    ),
)


class _FakeRawMessage:
    def __init__(self, input_tokens: int, output_tokens: int):
        self.usage_metadata = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        }


class _RecordingChatAnthropic:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.messages = None
        self.include_raw = None
        _RecordingChatAnthropic.instances.append(self)

    def with_structured_output(self, schema, include_raw=False):
        self.include_raw = include_raw
        return self

    def invoke(self, messages):
        self.messages = messages
        if self.include_raw:
            return {
                "raw": _FakeRawMessage(input_tokens=42, output_tokens=17),
                "parsed": _DUMMY_BUNDLE,
                "parsing_error": None,
            }
        return _DUMMY_BUNDLE


@pytest.fixture(autouse=True)
def _reset_recorder():
    _RecordingChatAnthropic.instances.clear()
    yield
    _RecordingChatAnthropic.instances.clear()


def test_system_prompt_injects_allowed_and_forbidden_sets():
    with patch("orchestrator.tool_architect.ChatAnthropic", _RecordingChatAnthropic):
        ToolArchitect().synthesize("parse an ISO-8601 duration string")

    system_content = _RecordingChatAnthropic.instances[0].messages[0][1]
    assert "pydantic" in system_content
    assert "httpx" in system_content
    assert "eval" in system_content
    assert "getattr" in system_content


def test_retry_prompt_includes_prior_code_and_error_feedback():
    with patch("orchestrator.tool_architect.ChatAnthropic", _RecordingChatAnthropic):
        ToolArchitect().synthesize(
            "parse an ISO-8601 duration string",
            attempt=2,
            prior_code="def broken(:\n    pass",
            error_feedback="SyntaxError: invalid syntax at line 1",
        )

    user_content = _RecordingChatAnthropic.instances[0].messages[1][1]
    assert "def broken(:" in user_content
    assert "SyntaxError: invalid syntax at line 1" in user_content


def test_first_attempt_prompt_has_no_retry_scaffolding():
    with patch("orchestrator.tool_architect.ChatAnthropic", _RecordingChatAnthropic):
        ToolArchitect().synthesize("parse an ISO-8601 duration string")

    user_content = _RecordingChatAnthropic.instances[0].messages[1][1]
    assert "previous attempt failed" not in user_content


def test_model_escalates_from_haiku_to_sonnet_on_retry():
    with patch("orchestrator.tool_architect.ChatAnthropic", _RecordingChatAnthropic):
        ToolArchitect().synthesize("task", attempt=1)
        ToolArchitect().synthesize("task", attempt=2, prior_code="x", error_feedback="y")

    assert _RecordingChatAnthropic.instances[0].kwargs["model"] == HAIKU_MODEL
    assert _RecordingChatAnthropic.instances[1].kwargs["model"] == SONNET_MODEL
    assert HAIKU_MODEL == "claude-haiku-4-5"
    assert SONNET_MODEL == "claude-sonnet-5"


def test_chat_anthropic_receives_max_tokens_and_no_sampling_params():
    with patch("orchestrator.tool_architect.ChatAnthropic", _RecordingChatAnthropic):
        ToolArchitect().synthesize("task")

    kwargs = _RecordingChatAnthropic.instances[0].kwargs
    assert kwargs.get("max_tokens") == 4096
    assert "temperature" not in kwargs
    assert "top_p" not in kwargs


def test_last_usage_extracted_from_include_raw_response():
    architect = ToolArchitect()
    assert architect.last_usage == {"input_tokens": 0, "output_tokens": 0, "model": None}

    with patch("orchestrator.tool_architect.ChatAnthropic", _RecordingChatAnthropic):
        bundle = architect.synthesize("task")

    assert bundle == _DUMMY_BUNDLE
    assert architect.last_usage == {
        "input_tokens": 42,
        "output_tokens": 17,
        "model": HAIKU_MODEL,
    }


_api_key = os.getenv("ANTHROPIC_API_KEY", "")


@pytest.mark.integration
@pytest.mark.skipif(
    not _api_key or _api_key == "your_api_key_here",
    reason="ANTHROPIC_API_KEY not set in .env — skipping live Tool Architect integration test",
)
def test_synthesize_iso8601_duration_parser_end_to_end():
    architect = ToolArchitect()
    bundle = architect.synthesize(
        "Parse an ISO-8601 duration string (e.g. 'P3DT4H5M') and return the total "
        "number of seconds it represents as an integer."
    )

    assert architect.last_usage["input_tokens"] > 0
    assert architect.last_usage["output_tokens"] > 0
    assert architect.last_usage["model"] == HAIKU_MODEL

    validation = validate_source(bundle.tool_code)
    assert validation.is_valid, validation.violations

    result = run_in_sandbox(
        bundle.tool_code,
        bundle.test_code,
        capability_lease=validation.capability_lease,
    )
    assert result.passed, result.stdout + result.stderr
