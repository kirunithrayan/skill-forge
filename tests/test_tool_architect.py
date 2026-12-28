import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import httpx
import pytest
from langchain_google_genai.chat_models import (
    GoogleAPIError,
    GoogleAuthenticationError,
    GoogleModelNotFoundError,
    GoogleRateLimitError,
)

from docker_sandbox.runner import run_in_sandbox
from orchestrator.tool_architect import (
    ESCALATION_MODEL,
    FAST_MODEL,
    ArchitectError,
    HopelessError,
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


class _RecordingChatModel:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.messages = None
        self.include_raw = None
        _RecordingChatModel.instances.append(self)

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
    _RecordingChatModel.instances.clear()
    yield
    _RecordingChatModel.instances.clear()


def test_system_prompt_injects_allowed_and_forbidden_sets():
    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", _RecordingChatModel):
        ToolArchitect().synthesize("parse an ISO-8601 duration string")

    system_content = _RecordingChatModel.instances[0].messages[0][1]
    assert "pydantic" in system_content
    assert "httpx" in system_content
    assert "eval" in system_content
    assert "getattr" in system_content


def test_retry_prompt_includes_prior_code_and_error_feedback():
    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", _RecordingChatModel):
        ToolArchitect().synthesize(
            "parse an ISO-8601 duration string",
            attempt=2,
            prior_code="def broken(:\n    pass",
            error_feedback="SyntaxError: invalid syntax at line 1",
        )

    user_content = _RecordingChatModel.instances[0].messages[1][1]
    assert "def broken(:" in user_content
    assert "SyntaxError: invalid syntax at line 1" in user_content


def test_first_attempt_prompt_has_no_retry_scaffolding():
    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", _RecordingChatModel):
        ToolArchitect().synthesize("parse an ISO-8601 duration string")

    user_content = _RecordingChatModel.instances[0].messages[1][1]
    assert "previous attempt failed" not in user_content


def test_model_escalates_from_fast_to_escalation_on_retry():
    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", _RecordingChatModel):
        ToolArchitect().synthesize("task", attempt=1)
        ToolArchitect().synthesize("task", attempt=2, prior_code="x", error_feedback="y")

    assert _RecordingChatModel.instances[0].kwargs["model"] == FAST_MODEL
    assert _RecordingChatModel.instances[1].kwargs["model"] == ESCALATION_MODEL
    assert FAST_MODEL == "gemini-3.5-flash-lite"
    assert ESCALATION_MODEL == "gemini-3.8-flash"


def test_chat_model_thinks_and_gets_no_sampling_params():
    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", _RecordingChatModel):
        ToolArchitect().synthesize("task")

    kwargs = _RecordingChatModel.instances[0].kwargs
    assert kwargs["max_tokens"] == 8192
    assert kwargs["thinking_level"] == "medium"
    assert "temperature" not in kwargs
    assert "top_p" not in kwargs


def test_last_usage_extracted_from_include_raw_response():
    architect = ToolArchitect()
    assert architect.last_usage == {"input_tokens": 0, "output_tokens": 0, "model": None}

    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", _RecordingChatModel):
        bundle = architect.synthesize("task")

    assert bundle == _DUMMY_BUNDLE
    assert architect.last_usage == {
        "input_tokens": 42,
        "output_tokens": 17,
        "model": FAST_MODEL,
    }


_BUNDLE_WITH_TYPO = _DUMMY_BUNDLE.model_copy(
    # Flash-Lite really wrote this now and then.
    update={"test_code": "from synthesized_tool import dummy_tool\n\ndef:\n    assert dummy_tool() == 1\n"}
)


def _model_answering(*bundles):
    answers = iter(bundles)

    class _Model(_RecordingChatModel):
        def invoke(self, messages):
            return super().invoke(messages) | {"parsed": next(answers)}

    return _Model


def test_code_with_a_typo_is_asked_for_again_within_the_same_attempt():
    architect = ToolArchitect()
    model = _model_answering(_BUNDLE_WITH_TYPO, _DUMMY_BUNDLE)
    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", model):
        assert architect.synthesize("task") == _DUMMY_BUNDLE

    # Both answers cost tokens.
    assert architect.last_usage == {"input_tokens": 84, "output_tokens": 34, "model": FAST_MODEL}


def test_a_second_typo_is_left_to_the_self_healing_loop():
    model = _model_answering(_BUNDLE_WITH_TYPO, _BUNDLE_WITH_TYPO, _DUMMY_BUNDLE)
    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", model):
        assert ToolArchitect().synthesize("task") == _BUNDLE_WITH_TYPO


def _overloaded() -> GoogleAPIError:
    return GoogleAPIError(503, {"error": {"code": 503, "message": "high demand"}})


def _failing_model(failures: dict):
    """A recording chat model that raises failures[model_name] when invoked."""

    class _FailingChatModel(_RecordingChatModel):
        def invoke(self, messages):
            exc = failures.get(self.kwargs["model"])
            if exc is not None:
                raise exc
            return super().invoke(messages)

    return _FailingChatModel


@pytest.mark.parametrize(
    "exc",
    [_overloaded(), GoogleRateLimitError("429 quota"), GoogleModelNotFoundError("404"),
     httpx.ReadTimeout("timed out")],
    ids=["overloaded", "quota", "retired", "timeout"],
)
@pytest.mark.parametrize("attempt", [1, 2])
def test_the_other_model_takes_over_when_one_is_unavailable(exc, attempt):
    architect = ToolArchitect()
    first, second = (FAST_MODEL, ESCALATION_MODEL) if attempt == 1 else (ESCALATION_MODEL, FAST_MODEL)
    model = _failing_model({first: exc})
    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", model):
        bundle = architect.synthesize(
            "task", attempt=attempt, prior_code="def broken(): ...", error_feedback="boom at line 1"
        )

    assert bundle == _DUMMY_BUNDLE
    used = [i.kwargs["model"] for i in _RecordingChatModel.instances]
    assert used == [first, second]
    assert architect.last_usage["model"] == second
    # The fallback still sees the failure it has to fix.
    retry_prompt = _RecordingChatModel.instances[1].messages[1][1]
    assert "def broken(): ..." in retry_prompt
    assert "boom at line 1" in retry_prompt


def test_both_models_unavailable_raises_for_the_orchestrator_to_handle():
    model = _failing_model({ESCALATION_MODEL: _overloaded(), FAST_MODEL: _overloaded()})
    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", model):
        with pytest.raises(ArchitectError, match="Google's models are overloaded"):
            ToolArchitect().synthesize("task", attempt=2)


def test_bad_api_key_does_not_trigger_fallback():
    model = _failing_model({ESCALATION_MODEL: GoogleAuthenticationError("401 API key not valid")})
    with patch("orchestrator.tool_architect.ChatGoogleGenerativeAI", model):
        with pytest.raises(HopelessError, match="Check GOOGLE_API_KEY"):
            ToolArchitect().synthesize("task", attempt=2)

    assert len(_RecordingChatModel.instances) == 1


@pytest.fixture
def slow_google(monkeypatch):
    """A local stand-in for Google: the big model never answers, Flash-Lite does at once."""
    answer = {"role": "model", "parts": [{"text": _DUMMY_BUNDLE.model_dump_json()}]}
    body = json.dumps({"candidates": [{"content": answer, "finishReason": "STOP"}]}).encode()

    class Google(BaseHTTPRequestHandler):
        def do_POST(self):
            if ESCALATION_MODEL in self.path:
                time.sleep(1.5)
                return
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Google)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GOOGLE_API_KEY", "not-a-real-key")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr("orchestrator.tool_architect.REQUEST_TIMEOUT_S", 1)
    yield
    server.shutdown()


def test_a_real_timeout_makes_the_other_model_take_over(slow_google):
    # With the real client: it reports a timeout with a class of its own (httpx2, not httpx).
    architect = ToolArchitect()
    assert architect.synthesize("task", attempt=2) == _DUMMY_BUNDLE
    assert architect.last_usage["model"] == FAST_MODEL


def test_no_internet_is_explained(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "not-a-real-key")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:9")  # nothing listens there
    with pytest.raises(ArchitectError, match="Check the internet connection"):
        ToolArchitect().synthesize("task")


_api_key = os.getenv("GOOGLE_API_KEY", "")


@pytest.mark.integration
@pytest.mark.skipif(
    not _api_key or _api_key == "your_api_key_here",
    reason="GOOGLE_API_KEY not set in .env — skipping live Tool Architect integration test",
)
def test_synthesize_iso8601_duration_parser_end_to_end():
    architect = ToolArchitect()
    bundle = architect.synthesize(
        "Parse an ISO-8601 duration string (e.g. 'P3DT4H5M') and return the total "
        "number of seconds it represents as an integer."
    )

    assert architect.last_usage["input_tokens"] > 0
    assert architect.last_usage["output_tokens"] > 0
    assert architect.last_usage["model"] == FAST_MODEL

    validation = validate_source(bundle.tool_code)
    assert validation.is_valid, validation.violations

    result = run_in_sandbox(
        bundle.tool_code,
        bundle.test_code,
        capability_lease=validation.capability_lease,
    )
    assert result.passed, result.stdout + result.stderr
