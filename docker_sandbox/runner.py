"""Ephemeral Docker sandbox runner for synthesized MCP tool code.

Executes a tool module and its pytest/Hypothesis test suite inside a
disposable skill-forge-sandbox:latest container with no privileges beyond
what its AST-derived capability lease grants: read-only rootfs, a tmpfs
/tmp for Hypothesis state, capped CPU/RAM/PIDs, a hard wall-clock timeout,
and network access only for the network_read lease.
"""

import os
import shutil
import tempfile
import time
from pathlib import Path

import docker
from pydantic import BaseModel

SANDBOX_IMAGE = "skill-forge-sandbox:latest"
TOOL_FILENAME = "synthesized_tool.py"
TEST_FILENAME = "test_synthesized_tool.py"


class SandboxExecutionResult(BaseModel):
    passed: bool
    exit_code: int
    stdout: str
    stderr: str
    duration_sec: float
    timed_out: bool


def run_in_sandbox(
    tool_code: str,
    test_code: str,
    capability_lease: str = "pure_compute",
    timeout_sec: int = 10,
) -> SandboxExecutionResult:
    host_dir = tempfile.mkdtemp(prefix="skill_forge_sandbox_")
    os.chmod(host_dir, 0o755)

    tool_path = Path(host_dir) / TOOL_FILENAME
    test_path = Path(host_dir) / TEST_FILENAME
    tool_path.write_text(tool_code)
    test_path.write_text(test_code)
    os.chmod(tool_path, 0o755)
    os.chmod(test_path, 0o755)

    client = docker.from_env()
    container = None
    timed_out = False
    exit_code = -1
    stdout_logs = ""
    stderr_logs = ""
    start = time.monotonic()

    try:
        container = client.containers.run(
            SANDBOX_IMAGE,
            command=["pytest", "-q", "--tb=short", "-p", "no:cacheprovider", TEST_FILENAME],
            working_dir="/sandbox",
            volumes={host_dir: {"bind": "/sandbox", "mode": "ro"}},
            read_only=True,
            tmpfs={"/tmp": "size=64m,mode=1777"},
            network_disabled=(capability_lease == "pure_compute"),
            mem_limit="256m",
            memswap_limit="256m",
            nano_cpus=500_000_000,
            pids_limit=64,
            environment={
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": "/sandbox",
                "HYPOTHESIS_STORAGE_DIRECTORY": "/tmp/.hypothesis",
            },
            detach=True,
        )

        try:
            result = container.wait(timeout=timeout_sec)
            exit_code = result.get("StatusCode", -1)
        except Exception:
            timed_out = True
            try:
                container.kill()
            except Exception:
                pass

        try:
            stdout_logs = container.logs(stdout=True, stderr=False).decode(errors="replace")
            stderr_logs = container.logs(stdout=False, stderr=True).decode(errors="replace")
        except Exception:
            pass
    finally:
        if container is not None:
            try:
                container.remove(force=True)
            except Exception:
                pass
        shutil.rmtree(host_dir, ignore_errors=True)

    duration = time.monotonic() - start
    passed = (not timed_out) and exit_code == 0

    return SandboxExecutionResult(
        passed=passed,
        exit_code=exit_code,
        stdout=stdout_logs,
        stderr=stderr_logs,
        duration_sec=duration,
        timed_out=timed_out,
    )
