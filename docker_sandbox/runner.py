"""Ephemeral Docker sandbox runner for synthesized MCP tool code.

Executes a tool module and its pytest/Hypothesis test suite inside a
disposable skill-forge-sandbox:latest container with no privileges beyond
what its AST-derived capability lease grants: read-only rootfs, a tmpfs
/tmp for Hypothesis state, capped CPU/RAM/PIDs/output, a hard wall-clock
timeout, and network access only for the network_read lease.
"""

import os
import re
import tempfile
import time
from contextlib import closing, suppress
from pathlib import Path

import docker
from docker.errors import APIError, DockerException, ImageNotFound
from docker.types import LogConfig
from pydantic import BaseModel

SANDBOX_IMAGE = "skill-forge-sandbox:latest"
OWNER_LABEL = "skill-forge.process"  # which process started a container
TOOL_FILENAME = "synthesized_tool.py"
TEST_FILENAME = "test_synthesized_tool.py"

# Half a CPU core needs 2-5 seconds for a normal test suite and over 10 for a big one,
# so a correct tool must not be killed just because the laptop is busy.
TIMEOUT_SEC = 30

# A sandbox lives for seconds. An older one belongs to a process that was killed
# before it could clean up.
ORPHAN_AGE_SEC = 600

# pytest prints failures and the summary last, so the end is the useful part.
MAX_OUTPUT_CHARS = 6000


class SandboxUnavailableError(RuntimeError):
    """Docker itself is the problem, not the code that was to be tested."""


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


def _write(path: Path, code: str) -> None:
    path.write_bytes(code.encode("utf-8", errors="replace"))
    path.chmod(0o755)


def _logs(container, **stream: bool) -> str:
    text = container.logs(tail=1000, **stream).decode(errors="replace")
    return text if len(text) <= MAX_OUTPUT_CHARS else f"[... cut ...]\n{text[-MAX_OUTPUT_CHARS:]}"


def run_in_sandbox(
    tool_code: str,
    test_code: str,
    capability_lease: str = "pure_compute",
    timeout_sec: int = TIMEOUT_SEC,
) -> SandboxExecutionResult:
    start = time.monotonic()
    with (
        closing(_connect()) as client,
        tempfile.TemporaryDirectory(prefix="skill_forge_sandbox_", ignore_cleanup_errors=True) as host_dir,
    ):
        os.chmod(host_dir, 0o755)
        _write(Path(host_dir) / TOOL_FILENAME, tool_code)
        _write(Path(host_dir) / TEST_FILENAME, test_code)

        try:
            _remove_orphans(client)
            # create + start, not run(): run() would try to download a missing
            # image and leaves the container behind if it cannot be started.
            container = client.containers.create(
                SANDBOX_IMAGE,
                # `timeout` ends an endless loop even if this process is gone by then.
                command=["timeout", "--signal=KILL", str(timeout_sec + 30),
                         "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", TEST_FILENAME],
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
        except DockerException as exc:
            raise SandboxUnavailableError(f"Docker could not create the sandbox: {exc}") from exc

        try:
            container.start()
            try:
                exit_code = container.wait(timeout=timeout_sec).get("StatusCode", -1)
                timed_out = False
            except Exception:  # requests raises different errors for a timeout
                exit_code = -1
                timed_out = True
                with suppress(APIError):  # it may have ended by itself just now
                    container.kill()
            stdout = _logs(container, stdout=True, stderr=False)
            stderr = _logs(container, stdout=False, stderr=True)
        except DockerException as exc:
            raise SandboxUnavailableError(f"Docker could not run the sandbox: {exc}") from exc
        finally:
            container.remove(force=True)

    # pytest also exits with 0 when every test was skipped, or if the tests end the process.
    some_test_passed = re.search(r"\b[1-9]\d* passed", stdout) is not None
    return SandboxExecutionResult(
        passed=not timed_out and exit_code == 0 and some_test_passed,
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        duration_sec=time.monotonic() - start,
        timed_out=timed_out,
    )
