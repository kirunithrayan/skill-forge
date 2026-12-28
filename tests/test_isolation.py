"""A forged tool only ever runs in the sandbox, so code that got past the gate gains nothing."""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastmcp import Client

from mcp_server.server import SkillForgeMCPServer
from security_gate.ast_validator import check_tool
from tests.helpers import assert_no_leftover_containers, call, make_record

# The gate reads source code, so it cannot see a name that is only put together while the
# code runs. This tool gets hold of the os module that way.
FOOLS_THE_GATE = '''
import functools, json

class Catch:
    found = []
    def __setattr__(self, name, value):
        self.found.append(value)

def f() -> dict:
    special = lambda word: "_" * 2 + word + "_" * 2
    functools.wraps(json.loads, assigned=(special("globals"),), updated=())(Catch())
    os = Catch.found[0][special("builtins")][special("import")]("os")
    try:
        os.mkdir("/sandbox/new")
        writable = True
    except OSError:
        writable = False
    return {"settings": dict(os.environ), "files": sorted(os.listdir(".")), "home": os.listdir("/home"),
            "network": sorted(os.listdir("/sys/class/net")), "user": os.getuid(), "writable": writable}
'''


@pytest.fixture
def server():
    return SkillForgeMCPServer(registry=object(), architect=object())


def test_a_tool_that_fools_the_gate_finds_nothing_worth_stealing(server, monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "not-for-tools")
    assert check_tool("f", FOOLS_THE_GATE).is_valid  # nothing to see for a static check
    server.hot_load_skill(make_record("f", FOOLS_THE_GATE))
    loot = call(server, "f")
    assert "not-for-tools" not in str(loot["settings"]) and "GOOGLE_API_KEY" not in loot["settings"]
    assert loot["files"] == ["call_tool.py", "request.json", "synthesized_tool.py"]
    assert loot["home"] == ["sandboxuser"]
    assert loot["network"] == ["lo"]  # no way out
    assert loot["user"] != 0
    assert loot["writable"] is False


def test_a_tool_cannot_change_the_libraries_of_the_server(server):
    server.hot_load_skill(make_record("f", (
        "import json\n"
        "def f() -> bool:\n"
        "    type.__setattr__(json.JSONDecoder, 'changed_by_tool', True)\n"
        "    return json.JSONDecoder.changed_by_tool\n"
    )))
    assert call(server, "f") is True
    assert not hasattr(json.JSONDecoder, "changed_by_tool")


def test_a_slow_tool_does_not_freeze_the_server(server, monkeypatch):
    server.hot_load_skill(make_record("f", "def f() -> bool:\n    return True\n"))
    others_were_served = threading.Event()
    monkeypatch.setattr("mcp_server.server.call_tool", lambda *args: others_were_served.wait(timeout=10))

    async def main():
        async with Client(server.mcp) as client:
            slow_call = asyncio.create_task(client.call_tool("f"))
            await asyncio.sleep(0.2)
            assert "f" in [tool.name for tool in await client.list_tools()]
            others_were_served.set()
            assert (await slow_call).data is True

    asyncio.run(main())


@pytest.mark.parametrize("arguments, message", [
    ({"n": -1}, "f failed: n must be positive"),
    ({"n": "x"}, "should be a valid integer"),
    ({}, "Missing required argument"),
])
def test_the_client_learns_why_a_call_failed(server, arguments, message):
    server.hot_load_skill(make_record("f", (
        "def f(n: int) -> int:\n    if n < 0:\n        raise ValueError('n must be positive')\n    return n\n"
    )))
    with pytest.raises(Exception, match=message):
        call(server, "f", **arguments)


# --- Honest tools of every kind work -------------------------------------------

HONEST_TOOLS = {  # source code, arguments, result
    "text in any script": ("def f(s: str) -> str:\n    return s[::-1]\n", {"s": "அஆ 😀 é"}, "é 😀 ஆஅ"),
    "pydantic model in and out": (
        "from datetime import date\nfrom pydantic import BaseModel\n"
        "class Trip(BaseModel):\n    start: date\n    days: int = 1\n"
        "def f(trip: Trip) -> list[Trip]:\n    return [trip]\n",
        {"trip": {"start": "2026-12-27"}}, [{"start": "2026-12-27", "days": 1}],
    ),
    "types in quotes": (
        "from pydantic import BaseModel\nclass Node(BaseModel):\n    v: 'int'\n    next: 'Node | None' = None\n"
        "def f() -> int:\n    return Node(v='3').v\n", {}, 3,
    ),
    "dataclass and namedtuple": (
        "from collections import namedtuple\nfrom dataclasses import dataclass\n@dataclass\nclass P:\n    a: int\n"
        "def f() -> dict[str, P]:\n    return {'p': P(namedtuple('Q', 'x y')(1, 2).y)}\n", {}, {"p": {"a": 2}},
    ),
    "typed dict": (
        "from typing_extensions import TypedDict\nclass R(TypedDict):\n    a: int\n"
        "def f() -> R:\n    return {'a': 4}\n", {}, {"a": 4},
    ),
    "date parsing": (
        "from datetime import datetime\ndef f() -> int:\n    return datetime.strptime('2 May 2024', '%d %B %Y').year\n",
        {}, 2024,
    ),
    "async function": ("async def f(n: int) -> int:\n    return n + 1\n", {"n": 1}, 2),
    "cached function": ("from functools import lru_cache\n@lru_cache\ndef f(n: int) -> int:\n    return n + 1\n", {"n": 1}, 2),
    "list without a type, and a print": ("def f() -> list:\n    print('hello')\n    return [1, 'a', None]\n", {}, [1, "a", None]),
    "big number": ("import math\ndef f(n: int) -> int:\n    return math.factorial(n)\n", {"n": 30}, 265252859812191058636308480000000),
    "a strict model": (
        "from datetime import date\nfrom pydantic import BaseModel, ConfigDict\n"
        "class Day(BaseModel):\n    model_config = ConfigDict(strict=True)\n    day: date\n"
        "def f(day: Day) -> int:\n    return day.day.year\n", {"day": {"day": "2026-12-27"}}, 2026,
    ),
    "long text in Tamil": ("def f(s: str) -> str:\n    return s * 1000\n", {"s": "வணக்கம் "}, "வணக்கம் " * 1000),
    "a Decimal instead of a float": ("from decimal import Decimal\ndef f() -> float:\n    return Decimal('2.68')\n", {}, 2.68),
    "a model instead of a dict": (
        "from pydantic import BaseModel\nclass P(BaseModel):\n    a: int\ndef f() -> dict:\n    return P(a=1)\n", {}, {"a": 1},
    ),
    "a map of models instead of dicts": (
        "from pydantic import BaseModel\nclass Row(BaseModel):\n    qty: int\n"
        "def f(s: str) -> list[dict]:\n    return map(lambda n: Row(qty=n), s.split(','))\n", {"s": "3,4"}, [{"qty": 3}, {"qty": 4}],
    ),
    "a generator in a dict": ("def f() -> dict[str, list[int]]:\n    return {'rows': (n for n in (1, 2))}\n", {}, {"rows": [1, 2]}),
    "a Decimal in a dataclass": (
        "from dataclasses import dataclass\nfrom decimal import Decimal\n@dataclass\nclass Loan:\n    emi: float\n"
        "def f() -> Loan:\n    return Loan(emi=Decimal('83.33'))\n", {}, {"emi": 83.33},
    ),
    "a strict model filled from JSON": (
        "from datetime import date\nfrom pydantic import BaseModel, ConfigDict\n"
        "class Holiday(BaseModel):\n    model_config = ConfigDict(strict=True)\n    when: date\n"
        "def f() -> Holiday:\n    return Holiday(when=date(2027, 1, 1)).model_dump(mode='json')\n", {}, {"when": "2027-01-01"},
    ),
    "a model that only its own code can fill": (
        "from pydantic import BaseModel, field_validator\nclass W(BaseModel):\n    kg: float\n"
        "    @field_validator('kg', mode='before')\n    @classmethod\n"
        "    def parse(cls, v: str) -> float:\n        return float(v.removesuffix(' kg'))\n"
        "def f() -> W:\n    return W(kg='3.5 kg')\n", {}, {"kg": 3.5},
    ),
    "text that looks like a date": (
        "from datetime import datetime\ndef f() -> datetime | str:\n    return '2026-01-01 10:00'\n", {}, "2026-01-01 10:00",
    ),
    "nothing": ("def f() -> None:\n    return None\n", {}, None),
}


@pytest.fixture(scope="module")
def results():
    """Every honest tool loaded and called, four at a time because each needs two containers."""
    def load_and_call(source_code: str, arguments: dict, _):
        server = SkillForgeMCPServer(registry=object(), architect=object())
        server.hot_load_skill(make_record("f", source_code))
        return call(server, "f", **arguments)

    with ThreadPoolExecutor(4) as pool:
        return {kind: pool.submit(load_and_call, *tool) for kind, tool in HONEST_TOOLS.items()}


def _plain(value):
    """FastMCP clients turn {"a": 1} with a known type into an object with the attribute a."""
    if isinstance(value, list):
        return [_plain(item) for item in value]
    fields = value if isinstance(value, dict) else getattr(value, "__dict__", None)
    return {name: _plain(item) for name, item in fields.items()} if fields is not None else value


@pytest.mark.parametrize("kind", HONEST_TOOLS)
def test_honest_tools_work(results, kind):
    result = json.loads(json.dumps(_plain(results[kind].result()), default=str))
    assert result == HONEST_TOOLS[kind][2]


def test_no_container_is_left_behind(results):
    assert_no_leftover_containers()
