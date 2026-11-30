from security_gate.ast_validator import validate_source


def test_pure_compute_tool_passes():
    source = """
from pydantic import BaseModel

class AddInput(BaseModel):
    a: int
    b: int

def add(input: AddInput) -> int:
    return input.a + input.b
"""
    result = validate_source(source)
    assert result.is_valid
    assert result.capability_lease == "pure_compute"
    assert result.violations == []


def test_httpx_import_grants_network_read_lease():
    source = """
import httpx

def fetch(url: str) -> int:
    response = httpx.get(url)
    return response.status_code
"""
    result = validate_source(source)
    assert result.is_valid
    assert result.capability_lease == "network_read"


def test_disallowed_import_is_blocked():
    source = """
import os

def danger() -> str:
    return os.getcwd()
"""
    result = validate_source(source)
    assert not result.is_valid
    assert any(v.rule == "disallowed_import" for v in result.violations)
    assert result.capability_lease == "pure_compute"


def test_eval_call_is_blocked():
    source = """
def danger(expr: str):
    return eval(expr)
"""
    result = validate_source(source)
    assert not result.is_valid
    assert any(v.rule == "blocked_name" and "eval" in v.detail for v in result.violations)


def test_eval_reference_without_call_is_blocked():
    source = """
def danger():
    sneaky = eval
    return sneaky
"""
    result = validate_source(source)
    assert not result.is_valid
    assert any(v.detail == "reference to blocked name 'eval'" for v in result.violations)


def test_getattr_setattr_open_are_blocked():
    for call in ["getattr(obj, 'x')", "setattr(obj, 'x', 1)", "open('f.txt')"]:
        source = f"""
def danger(obj):
    return {call}
"""
        result = validate_source(source)
        assert not result.is_valid, f"expected block for: {call}"


def test_dunder_sandbox_escape_chain_is_blocked():
    source = """
def danger():
    return ().__class__.__bases__[0].__subclasses__()
"""
    result = validate_source(source)
    assert not result.is_valid
    rules = {v.rule for v in result.violations}
    assert "blocked_attribute" in rules


def test_builtins_dict_escape_is_blocked():
    source = """
def danger():
    return __builtins__.__dict__['eval']('1+1')
"""
    result = validate_source(source)
    assert not result.is_valid


def test_syntax_error_is_reported():
    source = "def broken(:\n    pass"
    result = validate_source(source)
    assert not result.is_valid
    assert result.violations[0].rule == "syntax_error"


def test_multiple_violations_are_all_reported_and_deduped():
    source = """
import os
import subprocess

def danger():
    eval("1")
    eval("2")
"""
    result = validate_source(source)
    assert not result.is_valid
    rules = [v.rule for v in result.violations]
    assert rules.count("disallowed_import") == 2
    assert rules.count("blocked_name") == 2
