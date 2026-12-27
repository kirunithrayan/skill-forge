"""The runtime guard: what a loaded tool may do even if its code got past the AST gate."""

import asyncio
import http.server
import threading
import uuid

import httpx
import pytest
from fastmcp import Client

from mcp_server.server import SkillForgeMCPServer, _tool_builtins
from security_gate.ast_validator import check_tool, validate_source
from skill_registry.memory import SkillRecord

# Puts "len(().__class__.__base__.__subclasses__())" together while running, so that the
# text never appears in the source the gate reads.
HIDDEN = "S = ''.join(['len(().__cla', 'ss__.__ba', 'se__.__subcla', 'sses__())'])\n"


@pytest.fixture
def server(tmp_path):
    return SkillForgeMCPServer(object(), architect=object(), tools_dir=tmp_path)


def _load(server: SkillForgeMCPServer, source_code: str) -> None:
    server.hot_load_skill(SkillRecord(
        skill_id=str(uuid.uuid4()), tool_name="f", description="d", source_code=source_code,
        file_path="synthesized_tools/f.py", capability_lease="pure_compute",
    ))


def _call(server: SkillForgeMCPServer, **arguments):
    async def call():
        async with Client(server.mcp) as client:
            return (await client.call_tool("f", arguments)).data
    return asyncio.run(call())


def _run_without_gate(source_code: str, lease: str = "pure_compute"):
    """Run code the way the server would if the AST gate had missed it."""
    module = {"__name__": "synthesized_tools.f", "__builtins__": _tool_builtins(lease)}
    exec(source_code, module)
    return module["f"]()


@pytest.mark.parametrize("source", [
    HIDDEN + "def f(x: S = 1) -> int:\n    return 1\n",
    HIDDEN + "def f(x: list[S] = []) -> int:\n    return 1\n",
    "from pydantic import BaseModel\n" + HIDDEN + "class M(BaseModel):\n    x: S\ndef f() -> int:\n    return 1\n",
])
def test_a_string_put_together_at_runtime_is_not_run_as_code_while_loading(server, source):
    assert check_tool("f", source).is_valid  # nothing to see for a static check
    with pytest.raises(PermissionError, match="run a string as code"):
        _load(server, source)
    assert not server.is_live("f")


def test_a_string_put_together_at_runtime_is_not_run_as_code_during_a_call(server):
    _load(server, "from pydantic import TypeAdapter\n" + HIDDEN + "def f() -> str:\n    return str(TypeAdapter(S))\n")
    with pytest.raises(Exception, match="run a string as code"):
        _call(server)


@pytest.mark.parametrize("source", [
    "import uuid\ndef f(): return uuid.os.popen('echo hi').read()",
    "import json\ndef f(): return json.codecs.open('/etc/hostname').read()",
    "import json\ndef f(): return json.codecs.open('/tmp/skill_forge_guard_test', 'w')",
    "import uuid\ndef f(): return uuid.os.listdir('/')",
    "import uuid\ndef f(): return uuid.os.remove('/tmp/skill_forge_guard_test')",
])
def test_files_and_programs_stay_out_of_reach_even_without_the_gate(source):
    assert not validate_source(source).is_valid  # normally the gate stops these first
    with pytest.raises(PermissionError, match="a forged tool may not use"):
        _run_without_gate(source)


@pytest.fixture
def local_url():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    web = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{web.server_port}/"
    web.shutdown()
    web.server_close()


def test_only_the_network_lease_opens_the_network(server, local_url):
    fetch = f"import httpx\ndef f() -> int:\n    return httpx.get('{local_url}', trust_env=False).status_code\n"
    _load(server, fetch)  # importing httpx is what gives a tool the network_read lease
    assert _call(server) == 200
    with pytest.raises(httpx.ConnectError, match="a forged tool may not use 'socket"):
        _run_without_gate(fetch, lease="pure_compute")


@pytest.mark.parametrize("source, expected", [
    # Python loads _strptime and locale from disk the first time.
    ("from datetime import datetime\ndef f() -> int:\n    return datetime.strptime('2 May 2024', '%d %B %Y').year\n", 2024),
    # dataclasses and namedtuples are built from generated source code.
    ("from dataclasses import dataclass\ndef f() -> int:\n    @dataclass\n    class P:\n        a: 'int' = 2\n    return P().a\n", 2),
    ("from collections import namedtuple\ndef f() -> int:\n    return namedtuple('P', 'x y')(1, 2).y\n", 2),
    # Harmless quoted types are still evaluated.
    ("from pydantic import BaseModel\nclass Node(BaseModel):\n    v: 'int'\n    next: 'Node | None' = None\ndef f() -> int:\n    return Node(v='3').v\n", 3),
    ("from typing_extensions import TypedDict\nclass R(TypedDict):\n    a: int\ndef f() -> R:\n    return {'a': 4}\n", {"a": 4}),
])
def test_honest_tools_are_not_disturbed(server, source, expected):
    _load(server, source)
    result = _call(server)
    assert getattr(result, "__dict__", result) == expected


def test_the_rest_of_the_program_is_not_restricted(server, tmp_path):
    _load(server, "def f() -> int:\n    return 1\n")
    (tmp_path / "note.txt").write_text("hello")
    assert (tmp_path / "note.txt").read_text() == "hello"
    assert eval("len(().__class__.__base__.__subclasses__())") > 0
