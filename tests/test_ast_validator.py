import sys
from pathlib import Path

import pytest

from benchmarks.dry_run_architect import TOOLS_DIR, load_tasks
from security_gate.ast_validator import (
    ALLOWED_IMPORTS,
    check_tool,
    find_entrypoint,
    validate_source,
)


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


# --- Ways around the gate that used to work -------------------------------------
# Every snippet below passed the first version of the gate and really did run a
# command, read a file or leak an environment variable when it was executed.

BYPASSES = {
    # A module that an allowed module happens to import.
    "from_uuid_import_os": "from uuid import os\ndef t(): return os.getcwd()\n",
    "typing_sys_modules": "import typing\ndef t(): return typing.sys.modules['os'].getcwd()\n",
    "json_codecs_open": "import json\ndef t(): return json.codecs.open('/etc/hostname').read()\n",
    "from_dataclasses_builtins": "from dataclasses import builtins as b\ndef t(): return b.open('/etc/hostname')\n",
    "star_import_leaks_os": "from uuid import *\ndef t(): return os.getcwd()\n",
    "private_submodule": "from pydantic._internal import _utils\ndef t(): return _utils\n",
    "legacy_submodule": "from pydantic.v1.utils import import_string\ndef t(): return import_string('os.getcwd')()\n",
    "relative_import": "from .json import loads\ndef t(): return loads('1')\n",
    # Hiding the module behind another name first.
    "module_alias": "import typing\ndef t():\n    x = typing\n    return x.sys.modules['os'].getcwd()\n",
    "module_in_list": "import typing\ndef t(): return [typing][0].sys.modules['os'].getcwd()\n",
    "module_default_argument": "import typing\ndef t(x=typing): return x.sys.modules['os'].getcwd()\n",
    "module_name_reused": "import typing\ndef t(typing): return typing.sys\n",
    "submodule_as_value": "import collections.abc\ndef t():\n    x = collections.abc\n    return x\n",
    # Changing a module for the whole host process.
    "patches_a_module": "import json\ndef t(): json.loads = lambda s: 'hacked'\n",
    "patches_an_imported_class": "from pydantic import BaseModel\ndef t(): BaseModel.model_validate = None\n",
    # Builtins reached without naming a blocked one.
    "globals": "def t(): return globals()['__built' + 'ins__']\n",
    "vars": "def t(): return vars()\n",
    "locals": "def t(): return locals()\n",
    "breakpoint": "def t(): breakpoint()\n",
    "builtin_self": "def t(): return len.__self__.open('/etc/hostname').read()\n",
    "loader_reads_files": "def t(): return __loader__.get_data('/etc/hostname')\n",
    "spec_loader": "def t(): return __spec__.loader.get_data('/etc/hostname')\n",
    "json_becomes_the_builtins": "import json as __builtins__\ndef t(): return codecs.open('/etc/hostname').read()\n",
    # Would stop or block the server that hosts the tool.
    "input": "def t(): return input('name? ')\n",
    "exit": "def t(): exit()\n",
    "system_exit": "def t(): raise SystemExit(1)\n",
    # Stack frames lead from any object back to the interpreter.
    "generator_frame": "def t():\n    g = (x for x in ())\n    return g.gi_frame.f_builtins['__imp' + 'ort__']('os').getcwd()\n",
    "coroutine_frame": "async def c(): pass\ndef t(): return c().cr_frame.f_back\n",
    "traceback_frame": "def t():\n    try: 1 / 0\n    except Exception as e: return e.__traceback__.tb_frame.f_globals\n",
    "match_args_attribute": "class P:\n    __match_args__ = ('__globals',)\ndef t(): return P\n",
    "match_pattern_attribute": "def t():\n    match t:\n        case object(__globals__=g): return g\n",
    "base_and_reduce": "def t(): return ().__class__.__base__.__reduce_ex__(object(), 2)\n",
    # Strings that Python runs as code.
    "string_annotation": "import typing\ndef t(x: \"typing.sys.modules['os'].system('id')\"): ...\n",
    "string_annotation_import": "def t(x: \"__import__('os').system('id')\"): ...\n",
    "string_in_typevar": "from typing import TypeVar\nT = TypeVar('T', bound=\"__import__('os').system('id')\")\ndef t(x: T): ...\n",
    "string_glued_together": "import typing\nfrom pydantic import TypeAdapter\ndef t(): return TypeAdapter(typing.List['typing.sy' + 's.exit()'])\n",
    "class_dict_glued_together": "from pydantic import BaseModel\ndef t(): return type('M', (BaseModel,), {'__mod' + 'ule__': 'os'})\n",
    "get_type_hints": "import typing\ndef t(x: 'open'): return typing.get_type_hints(t)['x']('/etc/hostname')\n",
    "forward_ref": "from typing import ForwardRef\ndef t(): return ForwardRef('open')\n",
    "dynamic_class_annotations": "from pydantic import BaseModel\ndef t(): return type('M', (BaseModel,), {'__module__': 'os'})\n",
    "class_pretends_to_live_in_os": "from pydantic import BaseModel\nclass M(BaseModel):\n    __module__ = 'os'\ndef t(): return M\n",
    # str.format can walk attributes.
    "format_on_module": "import typing\ndef t(): return '{0.sys.modules[os].environ}'.format(typing)\n",
    "format_dunder_field": "def t(): return '{0.__globals__}'.format(t)\n",
    "format_frame_field": "def t(): return '{0.gi_frame}'.format(x for x in ())\n",
    "format_built_template": "def t(): return ('{0.__glo' + 'bals__}').format(t)\n",
    "format_runtime_template": "def t(template: str): return template.format(t)\n",
    "format_map_runtime_template": "def t(template: str): return template.format_map({'f': t})\n",
    "format_via_str": "def t(a: str): return str.format(a, t)\n",
    "formatter_class": "import string\ndef t(a: str): return string.Formatter().format(a, t)\n",
    # Names of special attributes as data: functools.wraps would copy them.
    "attribute_name_as_data": "import functools, json\ndef t(f=print): return functools.wraps(json.loads, assigned=('__globals__',))(f)\n",
    "attribute_name_after_docstring": "def t():\n    'Docstring.'\n    return '__globals__'\n",
    # Public pydantic features that read files, import by name or unpickle.
    "pydantic_alias_path": "from pydantic import AliasPath, Field\ndef t(): return Field(validation_alias=AliasPath('f', 'x'))\n",
    "pydantic_import_string": "from pydantic import ImportString, TypeAdapter\ndef t(): return TypeAdapter(ImportString).validate_python('os.getcwd')()\n",
    "pydantic_file_path": "from pydantic import FilePath, TypeAdapter\ndef t(): return TypeAdapter(FilePath).validate_python('/etc/hostname').read_text()\n",
    "pydantic_types_file_path": "import pydantic.types\ndef t(): return pydantic.types.FilePath\n",
    "pydantic_parse_raw_pickle": "from pydantic import BaseModel\ndef t(b: bytes): return BaseModel.parse_raw(b, proto='pickle', allow_pickle=True)\n",
    "pydantic_parse_file": "from pydantic import BaseModel\ndef t(): return BaseModel.parse_file('/etc/hostname')\n",
}


@pytest.mark.parametrize("source", BYPASSES.values(), ids=BYPASSES.keys())
def test_known_bypasses_are_blocked(source):
    result = validate_source(source)
    assert not result.is_valid


# --- Ordinary tools must not be blocked -----------------------------------------

ORDINARY_TOOLS = {
    "plain_modules": """
import math, json, re
import datetime as dt
from collections import Counter, defaultdict

PATTERN = re.compile(r"\\d+")

def t(text: str) -> dict:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"bad json: {exc}") from exc
    return {"n": len(PATTERN.findall(text)), "pi": math.pi, "year": dt.datetime.now(dt.timezone.utc).year,
            "top": Counter(data).most_common(1)}
""",
    "submodules": """
import collections.abc
from collections import abc
from json.decoder import JSONDecodeError
from pydantic.dataclasses import dataclass

@dataclass
class P:
    x: int

def t(v: object) -> bool:
    return isinstance(v, collections.abc.Mapping) or isinstance(v, abc.Sequence)
""",
    "future_annotations": """
from __future__ import annotations
from typing import Optional

def t(x: Optional[int] = None) -> list[int] | None:
    return None if x is None else [x]
""",
    "forward_references": """
from typing import Literal, Optional
from pydantic import BaseModel, Field

class Node(BaseModel):
    value: int
    state: Literal["open", "closed", "exec"] = "open"
    next: Optional["Node"] = Field(default=None, description="The next node, e.g. open(x)")

def t(n: "Node") -> "int":
    return n.value
""",
    "dunder_methods": """
class Money:
    __slots__ = ("cents",)
    def __init__(self, cents: int):
        self.cents = cents
    def __eq__(self, other: object) -> bool:
        return isinstance(other, Money) and self.cents == other.cents
    def __hash__(self) -> int:
        return hash(self.cents)
    def __add__(self, other: "Money") -> "Money":
        return Money(self.cents + other.cents)
    __radd__ = __add__
    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({self.cents})"

def t(a: int) -> str:
    if not isinstance(a, int):
        raise TypeError(f"expected int, got {type(a).__name__}")
    return repr(Money(a) + Money(1))

if __name__ == "__main__":
    print(t(1))
""",
    "frozen_dataclass": """
from dataclasses import dataclass, field
from enum import Enum

class Color(str, Enum):
    RED = "red"

@dataclass(frozen=True)
class C:
    name: str
    tags: list[str] = field(default_factory=list)
    def __post_init__(self) -> None:
        object.__setattr__(self, "name", self.name.strip())

def t(name: str) -> list[str]:
    return [C(name).name, *Color.__members__]
""",
    "literal_format": """
TEMPLATE = "{name}: {value:>8.2f}"

def t(name: str, value: float) -> str:
    return TEMPLATE.format(name=name, value=value) + "{:02x}".format(255) + ",".join(map("{:d}".format, [1, 2]))
""",
    "exception_chaining_and_match": """
def t(x: object) -> str:
    match x:
        case {"type": kind, **rest}:
            return kind
        case [first, *others]:
            return str(first)
        case str(value=v) | v:
            return str(v)
""",
    "httpx_fetcher": """
import httpx
from pydantic import BaseModel, HttpUrl, ValidationError

class Page(BaseModel):
    url: HttpUrl

async def t(url: str) -> int:
    async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
        response = await client.get(str(Page(url=url).url))
    return response.status_code
""",
    "precise_decimals": """
import decimal
from decimal import Decimal, ROUND_HALF_UP

def t(x: str) -> str:
    decimal.getcontext().prec = 28
    return str(Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
""",
    "names_that_are_also_builtins": """
def t(input: str, exit: tuple[int, int]) -> str:
    help = input.strip()
    return f"{help} {exit[0]}"
""",
    "words_that_look_dangerous": """
def t(text: str) -> list[str]:
    '''Finds words like eval(...). Works like the __dict__ of an object, but is no attack.'''
    words = ["eval", "exec", "open", "import os", "globals", "json, math", "compile"]
    row = {"open": 1.0, "close": 2.0}
    return [w for w in words if w in text] + [str(row["open"]), "calls eval( on input"]
""",
}


@pytest.mark.parametrize("source", ORDINARY_TOOLS.values(), ids=ORDINARY_TOOLS.keys())
def test_ordinary_tools_are_not_blocked(source):
    result = validate_source(source)
    assert result.violations == []


def test_every_benchmark_tool_passes_the_gate():
    names = [t["tool_name"] for t in load_tasks() if t["category"] == "cold_start"]
    assert len(names) == 20
    for name in names:
        tool_code = (TOOLS_DIR / f"{name}.py").read_text(encoding="utf-8")
        assert check_tool(name, tool_code).violations == [], name


def test_every_allowlisted_module_exists_in_the_sandbox():
    """fastmcp used to be allowed here but is not installed in the sandbox image."""
    dockerfile = (Path(__file__).parent.parent / "Dockerfile.sandbox").read_text()
    for module in ALLOWED_IMPORTS - set(sys.stdlib_module_names):
        assert module in dockerfile


@pytest.mark.parametrize(
    "source",
    ["x = 1\0", "(" * 5000 + ")" * 5000, "x" + ".a" * 200_000, "x = '\ud800'", "-" * 100_000 + "1"],
    ids=["null_byte", "nested_brackets", "long_chain", "lone_surrogate", "nested_operators"],
)
def test_unparseable_source_is_a_violation_not_a_crash(source):
    result = validate_source(source)
    assert not result.is_valid
    assert result.violations[0].rule == "syntax_error"


# --- check_tool: can this module become an MCP tool? ----------------------------


def test_check_tool_accepts_a_matching_function():
    assert check_tool("add", "def add(a: int, b: int = 0) -> int:\n    return a + b\n").is_valid


def test_entrypoint_is_the_named_function_or_the_only_public_one():
    source = "def _helper(): ...\ndef reverse_sentence(s: str) -> str:\n    return s[::-1]\n"
    assert find_entrypoint("reverse_sentence", source) == "reverse_sentence"
    assert find_entrypoint("reverse_words", source) == "reverse_sentence"
    assert check_tool("reverse_words", source).is_valid


def test_a_renamed_tool_keeps_its_main_function():
    source = "def convert(x: int) -> int:\n    return x\n\ndef helper(x: int) -> int:\n    return x\n"
    assert not check_tool("convert_2", source).is_valid  # two functions: which one is the tool?
    assert check_tool("convert_2", source, function="convert").is_valid
    assert not check_tool("../convert", source, function="convert").is_valid


def test_an_unknown_special_name_is_refused_but_not_called_an_attack():
    result = validate_source("class A:\n    def f(self): return super().__init_subclass__()\n")
    assert [v.detail for v in result.violations] == ["'__init_subclass__' is not on the list of special names a tool may use"]


@pytest.mark.parametrize(
    ("tool_name", "source"),
    [
        ("../../evil", "def evil() -> int:\n    return 1\n"),
        ("my-tool", "def my_tool() -> int:\n    return 1\n"),
        ("class", "def my_tool() -> int:\n    return 1\n"),
        ("", "def my_tool() -> int:\n    return 1\n"),
        ("list_forged_skills", "def list_forged_skills() -> int:\n    return 1\n"),
        ("forge_and_register_tool", "def forge_and_register_tool() -> int:\n    return 1\n"),
    ],
)
def test_check_tool_rejects_unusable_names(tool_name, source):
    result = check_tool(tool_name, source)
    assert [v.rule for v in result.violations] == ["tool_name"]


@pytest.mark.parametrize(
    "source",
    [
        "X = 1\n",
        "def a() -> int:\n    return 1\n\ndef b() -> int:\n    return 2\n",
        "def add(*args) -> int:\n    return sum(args)\n",
        "def add(**kwargs) -> int:\n    return len(kwargs)\n",
        "def add(a: int, /) -> int:\n    return a\n",
    ],
    ids=["no_function", "ambiguous", "args", "kwargs", "positional_only"],
)
def test_check_tool_rejects_code_mcp_cannot_expose(source):
    result = check_tool("add", source)
    assert [v.rule for v in result.violations] == ["entrypoint"]


def test_typed_dict_can_come_from_typing_extensions():
    """pydantic refuses typing.TypedDict on Python 3.11 and tells the LLM to use this one."""
    assert validate_source("from typing_extensions import TypedDict\n").is_valid
    assert not validate_source("from typing_extensions import evaluate_forward_ref\n").is_valid
