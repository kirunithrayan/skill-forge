"""Ephemeral Docker sandbox: the only place where forged code ever runs.

    run_in_sandbox   runs a new tool's pytest/Hypothesis suite
    describe_tool    finds out which arguments a tool takes and what it returns
    call_tool        calls a finished tool for an MCP client

Each of them starts a disposable skill-forge-sandbox:latest container with no
privileges beyond what the tool's AST-derived capability lease grants: read-only
rootfs, a tmpfs /tmp, capped CPU/RAM/PIDs/output, a hard wall-clock timeout, and
network access only for the network_read lease. The container knows nothing but
the tool's own files: no API key, no project folder, no other tool.
"""

import json
import os
import re
import tempfile
import threading
import time
from contextlib import closing, suppress
from pathlib import Path
from typing import NamedTuple

import docker
import requests
from docker.errors import APIError, DockerException, ImageNotFound
from docker.types import LogConfig
from pydantic import BaseModel

SANDBOX_IMAGE = "skill-forge-sandbox:latest"
OWNER_LABEL = "skill-forge.process"  # which process started a container
TOOL_FILENAME = "synthesized_tool.py"
TEST_FILENAME = "test_synthesized_tool.py"
CALL_SCRIPT = Path(__file__).with_name("call_tool.py")

# Half a CPU core needs 2-5 seconds for a normal test suite and over 10 for a big one,
# so a correct tool must not be killed just because the laptop is busy.
TIMEOUT_SEC = 30

# Every container may use half a core and 256 MB. More of them have to wait.
_free_slots = threading.BoundedSemaphore(4)

# A sandbox lives for seconds. An older one belongs to a process that was killed
# before it could clean up.
ORPHAN_AGE_SEC = 600

# pytest prints failures and the summary last, so the end is the useful part.
MAX_OUTPUT_CHARS = 6000


# What the Docker client raises. The second one: Docker was stopped while we were talking to it.
DOCKER_ERRORS = (DockerException, requests.RequestException)


class SandboxUnavailableError(RuntimeError):
    """Docker itself is the problem, not the code that was to be tested."""


class ToolFailedError(ValueError):
    """The tool itself is the problem. The message says what went wrong."""


class ContainerRun(NamedTuple):
    exit_code: int
    timed_out: bool
    stdout: str
    stderr: str
    duration_sec: float


class SandboxExecutionResult(BaseModel):
    passed: bool
    exit_code: int
    stdout: str
    stderr: str
    duration_sec: float
    timed_out: bool


def _connect() -> docker.DockerClient:
    try:
        return docker.from_env()
    except DockerException as exc:
        raise SandboxUnavailableError(
            "Cannot reach Docker, so the tool cannot be tested. Check that Docker is running and "
            'that this user may use it (start the backend with: sg docker -c "...").'
        ) from exc


def _image_missing() -> SandboxUnavailableError:
    return SandboxUnavailableError(
        f"The sandbox image {SANDBOX_IMAGE} does not exist yet. Build it once with: "
        f"docker build -t {SANDBOX_IMAGE} -f Dockerfile.sandbox ."
    )


def check_sandbox() -> None:
    """Raise SandboxUnavailableError if tools could not be tested on this machine."""
    with closing(_connect()) as client:
        try:
            client.images.get(SANDBOX_IMAGE)
        except ImageNotFound as exc:
            raise _image_missing() from exc


def _remove_orphans(client: docker.DockerClient) -> None:
    for container in client.containers.list(all=True, sparse=True, filters={"label": OWNER_LABEL}):
        if time.time() - container.attrs["Created"] > ORPHAN_AGE_SEC:
            with suppress(APIError):  # another process may be removing it, too
                container.remove(force=True)


def _run_container(files: dict[str, str], command: list[str], capability_lease: str, timeout_sec: int) -> ContainerRun:
    """Run a command next to the given files in a new, locked container."""
    with (
        _free_slots,
        closing(_connect()) as client,
        tempfile.TemporaryDirectory(prefix="skill_forge_sandbox_", ignore_cleanup_errors=True) as host_dir,
    ):
        start = time.monotonic()
        os.chmod(host_dir, 0o755)
        for name, content in files.items():
            path = Path(host_dir) / name
            path.write_bytes(content.encode("utf-8", errors="replace"))
            path.chmod(0o644)

        try:
            _remove_orphans(client)
            # create + start, not run(): run() would try to download a missing
            # image and leaves the container behind if it cannot be started.
            container = client.containers.create(
                SANDBOX_IMAGE,
                # `timeout` ends an endless loop even if this process is gone by then.
                command=["timeout", "--signal=KILL", str(timeout_sec + 30), *command],
                working_dir="/sandbox",
                labels={OWNER_LABEL: str(os.getpid())},
                volumes={host_dir: {"bind": "/sandbox", "mode": "ro"}},
                read_only=True,
                tmpfs={"/tmp": "size=64m,mode=1777"},
                network_disabled=(capability_lease == "pure_compute"),
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
                mem_limit="256m",
                memswap_limit="256m",
                nano_cpus=500_000_000,
                pids_limit=64,
                log_config=LogConfig(type=LogConfig.types.JSON, config={"max-size": "5m", "max-file": "1"}),
                environment={
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPATH": "/sandbox",
                    "HYPOTHESIS_STORAGE_DIRECTORY": "/tmp/.hypothesis",
                },
            )
        except ImageNotFound as exc:
            raise _image_missing() from exc
        except DOCKER_ERRORS as exc:
            raise SandboxUnavailableError(f"Docker could not create the sandbox: {exc}") from exc

        try:
            container.start()
            try:
                exit_code = container.wait(timeout=timeout_sec).get("StatusCode", -1)
                timed_out = False
            except Exception:  # requests raises different errors for a timeout
                exit_code = -1
                timed_out = True
                with suppress(*DOCKER_ERRORS):  # it may have ended by itself just now
                    container.kill()
            stdout = container.logs(stdout=True, stderr=False).decode(errors="replace")
            stderr = container.logs(stdout=False, stderr=True).decode(errors="replace")
        except DOCKER_ERRORS as exc:
            raise SandboxUnavailableError(f"Docker could not run the sandbox: {exc}") from exc
        finally:
            with suppress(*DOCKER_ERRORS):  # whatever is left is removed later as an orphan
                container.remove(force=True)

        return ContainerRun(exit_code, timed_out, stdout, stderr, time.monotonic() - start)


def _end_of(text: str) -> str:
    return text if len(text) <= MAX_OUTPUT_CHARS else f"[... cut ...]\n{text[-MAX_OUTPUT_CHARS:]}"


def run_in_sandbox(
    tool_code: str,
    test_code: str,
    capability_lease: str = "pure_compute",
    timeout_sec: int = TIMEOUT_SEC,
) -> SandboxExecutionResult:
    """Run a new tool's test suite."""
    run = _run_container(
        {TOOL_FILENAME: tool_code, TEST_FILENAME: test_code},
        ["pytest", "-q", "--tb=short", "-p", "no:cacheprovider", TEST_FILENAME],
        capability_lease,
        timeout_sec,
    )
    # pytest also exits with 0 when every test was skipped, or if the tests end the process.
    some_test_passed = re.search(r"\b[1-9]\d* passed", run.stdout) is not None
    return SandboxExecutionResult(
        passed=not run.timed_out and run.exit_code == 0 and some_test_passed,
        exit_code=run.exit_code,
        stdout=_end_of(run.stdout),
        stderr=_end_of(run.stderr),
        duration_sec=run.duration_sec,
        timed_out=run.timed_out,
    )


def _ask_tool(tool_code: str, capability_lease: str, timeout_sec: int, request: dict, expected: set[str]) -> dict:
    """Let call_tool.py answer a request about the tool. Raises ToolFailedError if it can't."""
    run = _run_container(
        {
            TOOL_FILENAME: tool_code,
            CALL_SCRIPT.name: CALL_SCRIPT.read_text(encoding="utf-8"),
            "request.json": json.dumps(request),
        },
        ["python", CALL_SCRIPT.name],
        capability_lease,
        timeout_sec,
    )
    if run.timed_out:
        raise ToolFailedError(f"it took longer than {timeout_sec} seconds and was stopped")
    if run.exit_code == 137:
        raise ToolFailedError("it was stopped, most likely because it used more than 256 MB of memory")
    try:
        answer = json.loads(run.stdout)
        json.dumps(answer, ensure_ascii=False).encode()  # fails for half an emoji, which would crash the MCP server
    except (ValueError, RecursionError):
        answer = None
    if isinstance(answer, dict) and "error" in answer:
        raise ToolFailedError(str(answer["error"])[:MAX_OUTPUT_CHARS])
    if not isinstance(answer, dict) or not expected <= answer.keys():
        raise ToolFailedError(f"it ended without a usable answer (exit code {run.exit_code})")
    return answer


def usable_schemas(*schemas: dict | None) -> bool:
    """Schemas come out of the sandbox, so the tool may have written anything into them.

    One that refers to an address outside of itself would make an MCP client open that address.
    And a client that finds one schema of another type than "object" refuses all tools.
    """
    return all(isinstance(schema, dict) and schema.get("type") == "object" for schema in schemas) and not re.search(
        r'"\$ref": "(?!#)', json.dumps(schemas)
    )


def describe_tool(
    tool_code: str, function_name: str, capability_lease: str, timeout_sec: int = TIMEOUT_SEC
) -> tuple[dict, dict]:
    """The JSON schemas of the function's arguments and of its result."""
    request = {"function": function_name}
    answer = _ask_tool(tool_code, capability_lease, timeout_sec, request, {"parameters", "output_schema"})
    schemas = answer["parameters"], answer["output_schema"]
    if not usable_schemas(*schemas):
        raise ToolFailedError("its arguments or its result cannot be described to an MCP client")
    return schemas


def call_tool(
    tool_code: str, function_name: str, capability_lease: str, arguments: dict, timeout_sec: int = TIMEOUT_SEC
):
    """Call the function with arguments from an MCP client and return its result as JSON data."""
    request = {"function": function_name, "arguments": arguments}
    return _ask_tool(tool_code, capability_lease, timeout_sec, request, {"result"})["result"]
