import json

import docker
from fastapi.testclient import TestClient

from api.app import create_app
from docker_sandbox.runner import SANDBOX_IMAGE
from mcp_server.server import SkillForgeMCPServer
from orchestrator.tool_architect import SynthesizedToolBundle
from skill_registry.memory import SkillRegistry

VALID_TOOL_CODE = """
def add_numbers(a: int, b: int) -> int:
    return a + b
"""

VALID_TEST_CODE = """
from synthesized_tool import add_numbers

def test_add_numbers():
    assert add_numbers(2, 3) == 5
"""


class FakeArchitect:
    def __init__(self, bundles_by_attempt: dict):
        self.bundles_by_attempt = bundles_by_attempt

    def synthesize(self, task_description, attempt=1, prior_code=None, error_feedback=None):
        return self.bundles_by_attempt[attempt]


def _bundle(tool_name: str, tool_code: str, test_code: str) -> SynthesizedToolBundle:
    return SynthesizedToolBundle(
        tool_name=tool_name,
        description=f"{tool_name} test fixture",
        tool_code=tool_code,
        test_code=test_code,
    )


def _parse_sse(text: str) -> list[dict]:
    events = []
    for chunk in text.strip().split("\n\n"):
        if not chunk:
            continue
        line = chunk.removeprefix("data: ")
        events.append(json.loads(line))
    return events


def _assert_no_leftover_containers():
    client = docker.from_env()
    leftover = client.containers.list(all=True, filters={"ancestor": SANDBOX_IMAGE})
    assert leftover == []


def _build_client(tmp_path, architect=None):
    registry = SkillRegistry(storage_path=":memory:")
    server = SkillForgeMCPServer(registry, architect=architect, tools_dir=tmp_path)
    return TestClient(create_app(server)), server


def test_health_check_returns_ok(tmp_path):
    client, _ = _build_client(tmp_path)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.json()["architect"] in {"gemini", "offline"}


def test_forge_stream_runs_pipeline_and_registers_skill(tmp_path):
    architect = FakeArchitect({1: _bundle("add_numbers", VALID_TOOL_CODE, VALID_TEST_CODE)})
    client, _ = _build_client(tmp_path, architect=architect)

    resp = client.post(
        "/api/forge/stream", json={"task_description": "add two integers together"}
    )
    assert resp.status_code == 200
    events = _parse_sse(resp.text)

    stage_nodes = [e["node"] for e in events if e["type"] == "stage"]
    assert stage_nodes == ["lookup", "synthesize", "security_gate", "sandbox", "register"]

    done = events[-1]
    assert done["type"] == "done"
    assert done["status"] == "succeeded"
    assert done["execution_mode"] == "cold_start"
    assert done["tool_name"] == "add_numbers"
    assert done["loaded"] is True

    skills = client.get("/api/skills").json()
    match = next(s for s in skills if s["tool_name"] == "add_numbers")
    assert match["approved"] is False
    assert match["live"] is True
    assert "def add_numbers" in match["source_code"]

    _assert_no_leftover_containers()


def test_approve_skill_flips_approved_and_404_for_unknown(tmp_path):
    architect = FakeArchitect({1: _bundle("add_numbers", VALID_TOOL_CODE, VALID_TEST_CODE)})
    client, _ = _build_client(tmp_path, architect=architect)
    client.post("/api/forge/stream", json={"task_description": "add two integers together"})

    resp = client.post("/api/skills/add_numbers/approve")
    assert resp.status_code == 200
    assert resp.json()["approved"] is True

    resp_404 = client.post("/api/skills/does_not_exist/approve")
    assert resp_404.status_code == 404


def test_delete_skill_unloads_from_live_server(tmp_path):
    architect = FakeArchitect({1: _bundle("add_numbers", VALID_TOOL_CODE, VALID_TEST_CODE)})
    client, _ = _build_client(tmp_path, architect=architect)
    client.post("/api/forge/stream", json={"task_description": "add two integers together"})

    resp = client.delete("/api/skills/add_numbers")
    assert resp.status_code == 200
    assert resp.json() == {"tool_name": "add_numbers", "unloaded": True}

    skills = client.get("/api/skills").json()
    match = next(s for s in skills if s["tool_name"] == "add_numbers")
    assert match["live"] is False
