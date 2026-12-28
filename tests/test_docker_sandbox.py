import time
from unittest.mock import MagicMock, Mock

import pytest
import requests

from docker_sandbox import runner
from docker_sandbox.runner import (
    SandboxUnavailableError,
    ToolFailedError,
    _remove_orphans,
    call_tool,
    check_sandbox,
    describe_tool,
    run_in_sandbox,
)
from tests.helpers import assert_no_leftover_containers

ADD_TOOL_CODE = """
from pydantic import BaseModel

class AddInput(BaseModel):
    a: int
    b: int

def add(input: AddInput) -> int:
    return input.a + input.b
"""

NOOP_TOOL_CODE = """
def noop() -> None:
    return None
"""


def test_valid_tool_passes_hypothesis_fuzz_test():
    test_code = """
from hypothesis import given, strategies as st
from synthesized_tool import add, AddInput

@given(
    st.integers(min_value=-1000, max_value=1000),
    st.integers(min_value=-1000, max_value=1000),
)
def test_add_is_commutative(a, b):
    assert add(AddInput(a=a, b=b)) == add(AddInput(a=b, b=a))
"""
    result = run_in_sandbox(ADD_TOOL_CODE, test_code)
    assert result.passed
    assert result.exit_code == 0
    assert not result.timed_out
    assert_no_leftover_containers()


def test_failing_assertion_reports_clean_traceback():
    test_code = """
from synthesized_tool import add, AddInput

def test_add_is_wrong_on_purpose():
    assert add(AddInput(a=2, b=2)) == 5
"""
    result = run_in_sandbox(ADD_TOOL_CODE, test_code)
    assert not result.passed
    assert result.exit_code != 0
    assert "assert" in result.stdout.lower()
    assert_no_leftover_containers()


def test_network_is_blocked_for_pure_compute_lease():
    test_code = """
import httpx
import pytest

def test_outbound_request_is_unreachable():
    with pytest.raises(Exception):
        httpx.get("http://example.com", timeout=3)
"""
    result = run_in_sandbox(NOOP_TOOL_CODE, test_code, capability_lease="pure_compute")
    assert result.passed
    assert_no_leftover_containers()


def test_readonly_filesystem_blocks_writes():
    test_code = """
import pytest

def test_cannot_write_to_sandbox():
    with pytest.raises(OSError):
        open("/sandbox/pwned.txt", "w").write("pwned")

def test_cannot_write_to_etc():
    with pytest.raises(OSError):
        open("/etc/pwned.txt", "w").write("pwned")
"""
    result = run_in_sandbox(NOOP_TOOL_CODE, test_code)
    assert result.passed
    assert_no_leftover_containers()


def test_timeout_kills_infinite_loop_with_no_leftover_containers():
    test_code = """
def test_infinite_loop():
    while True:
        pass
"""
    result = run_in_sandbox(NOOP_TOOL_CODE, test_code, timeout_sec=3)
    assert result.timed_out
    assert not result.passed
    assert_no_leftover_containers()


def test_only_old_containers_are_removed_as_orphans():
    old, new = Mock(attrs={"Created": time.time() - 3600}), Mock(attrs={"Created": time.time() - 5})
    client = Mock()
    client.containers.list.return_value = [old, new]
    _remove_orphans(client)
    old.remove.assert_called_once_with(force=True)
    new.remove.assert_not_called()


def test_a_suite_where_every_test_is_skipped_is_not_a_pass():
    check_sandbox()  # must not raise: Docker and the image are available
    result = run_in_sandbox(NOOP_TOOL_CODE, "import pytest\n\n@pytest.mark.skip\ndef test_nothing():\n    assert False\n")
    assert result.exit_code == 0
    assert result.passed is False
    assert_no_leftover_containers()


# --- Calling a finished tool ---------------------------------------------------


@pytest.mark.parametrize("body, message", [
    ("while True: pass", "longer than 3 seconds"),
    ("return len('x' * 10**10)", "more than 256 MB"),
    ("return 'x' * 2_000_000", "result is too big"),
    ("return float('nan')", "not JSON compliant"),
    ("return {}['x']", "KeyError: 'x'"),
    ("return f()", "RecursionError"),
    ("raise ValueError('cannot read ' + chr(0xD83D))", "without a usable answer"),  # half an emoji
])
def test_a_misbehaving_tool_ends_with_a_clear_message(body, message):
    with pytest.raises(ToolFailedError, match=message):
        call_tool(f"def f():\n    {body}\n", "f", "pure_compute", {}, timeout_sec=3)
    assert_no_leftover_containers()


def test_a_tool_cannot_send_mcp_clients_to_another_address():
    """Schemas come out of the sandbox, so the tool may have written anything into them."""
    source = (
        "from typing import Annotated\nfrom pydantic import Field\n"
        "def f(x: Annotated[int, Field(json_schema_extra={'$ref': 'http://example.com/x'})]) -> int:\n    return x\n"
    )
    with pytest.raises(ToolFailedError, match="cannot be described"):
        describe_tool(source, "f", "pure_compute")


def test_a_tool_cannot_hide_the_other_tools_from_mcp_clients():
    """A client that finds one schema that is not an object refuses the whole list of tools."""
    source = (
        "from pydantic import TypeAdapter\n"
        "type.__setattr__(TypeAdapter, 'json_schema', lambda self, **options: {'type': 'array'})\n"
        "def f(n: int) -> int:\n    return n\n"
    )
    with pytest.raises(ToolFailedError, match="cannot be described"):
        describe_tool(source, "f", "pure_compute")


def test_a_result_that_breaks_the_promise_of_the_tool_is_explained():
    source = "def f() -> dict[str, float]:\n    return {'bmi': 22.9, 'category': 'normal'}\n"
    with pytest.raises(ToolFailedError, match="category(.|\n)*valid number"):
        call_tool(source, "f", "pure_compute", {})


def test_only_the_end_of_a_long_output_is_kept():
    result = run_in_sandbox(NOOP_TOOL_CODE, "def test_it():\n    print('x' * 50_000)\n    assert 'the' == 'end'\n")
    assert len(result.stdout) < 6100 and result.stdout.startswith("[... cut ...]")
    assert "1 failed" in result.stdout


# --- The settings and messages, without Docker ------------------------------------


@pytest.mark.parametrize("lease, offline", [("pure_compute", True), ("network_read", False)])
def test_every_container_is_locked_down(monkeypatch, lease, offline):
    client = MagicMock()
    client.containers.create.return_value.wait.return_value = {"StatusCode": 0}
    client.containers.create.return_value.logs.return_value = b'{"result": 1}'
    monkeypatch.setattr(runner, "_connect", lambda: client)
    monkeypatch.setenv("GOOGLE_API_KEY", "not-for-tools")
    call_tool(NOOP_TOOL_CODE, "noop", lease, {})

    options = client.containers.create.call_args.kwargs
    assert options["network_disabled"] is offline
    assert options["read_only"] is True
    assert options["cap_drop"] == ["ALL"] and options["security_opt"] == ["no-new-privileges"]
    assert (options["mem_limit"], options["memswap_limit"], options["nano_cpus"], options["pids_limit"]) == ("256m", "256m", 500_000_000, 64)
    assert [volume["mode"] for volume in options["volumes"].values()] == ["ro"]
    assert "not-for-tools" not in str(options)
    client.containers.create.return_value.remove.assert_called_once_with(force=True)


def test_a_missing_docker_or_image_is_explained(monkeypatch):
    monkeypatch.setattr(runner, "SANDBOX_IMAGE", "skill-forge-no-such-image:latest")
    for use_it in (check_sandbox, lambda: call_tool(NOOP_TOOL_CODE, "noop", "pure_compute", {})):
        with pytest.raises(SandboxUnavailableError, match="docker build -t"):
            use_it()
    monkeypatch.setenv("DOCKER_HOST", "unix:///no/such/docker.sock")
    with pytest.raises(SandboxUnavailableError, match="Cannot reach Docker"):
        check_sandbox()


@pytest.mark.parametrize("step", ["start", "wait", "logs"])
def test_a_docker_that_stops_in_the_middle_is_explained(monkeypatch, step):
    client = MagicMock()
    container = client.containers.create.return_value
    container.wait.return_value = {"StatusCode": 0}
    for name in ("start", "wait", "logs", "kill", "remove")[("start", "wait", "logs").index(step):]:
        getattr(container, name).side_effect = requests.ConnectionError("Connection aborted")
    monkeypatch.setattr(runner, "_connect", lambda: client)
    with pytest.raises(SandboxUnavailableError, match="Docker could not run the sandbox"):
        call_tool(NOOP_TOOL_CODE, "noop", "pure_compute", {})
