import time
from unittest.mock import Mock

from docker_sandbox.runner import _remove_orphans, check_sandbox, run_in_sandbox
from tests.docker_check import assert_no_leftover_containers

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
