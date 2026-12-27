"""Runtime guard: watches forged tools after they are loaded.

The AST gate reads source code, so it cannot see a string that a tool only puts
together while it runs. But Python announces every sensitive action to its "audit
hooks" just before doing it, and a hook can stop the action by raising an error.
The hook below refuses what no forged tool may do, however the code got there:

  - open a file, start a program or call into a C library
  - use the network without the network_read lease
  - run a string as code if the AST gate would refuse that string

It only acts when a forged tool is behind the action. The rest of the process (LLM
client, Docker, database) is not affected.
"""

import ast
import collections
import dataclasses
import os
import sys
import sysconfig
import threading
from contextlib import contextmanager
from typing import Any

from security_gate.ast_validator import CapabilityLease, validate_source

# Key in the restricted builtins that only forged tools get. It marks their code.
LEASE_KEY = "__capability_lease__"

REFUSED_ACTIONS = (
    "open", "os.", "subprocess.", "pty.", "shutil.", "ctypes.", "mmap.", "socket.",
    "gc.", "marshal.", "pickle.", "code.__new__", "sys.settrace", "sys.setprofile",
)

# Python's own code generators, and the parser that validate_source itself uses.
CODE_GENERATORS = {ast.__file__, collections.__file__, dataclasses.__file__}
IMPORT_SYSTEM = "<frozen importlib"

# The standard library and the installed packages. Reading these is harmless and
# happens on its own, e.g. when httpx loads its certificates.
PYTHON_FOLDERS = tuple(
    os.path.realpath(sysconfig.get_path(name)) + os.sep for name in ("stdlib", "purelib", "platlib")
)

_loading = threading.local()


@contextmanager
def loading_tool(lease: CapabilityLease):
    """While a tool is being loaded, pydantic and FastMCP evaluate its annotations."""
    _loading.lease = lease
    try:
        yield
    finally:
        _loading.lease = None


def _lease_of_running_tool() -> CapabilityLease | None:
    """The lease of the forged tool behind the current action, or None if there is none."""
    frame = sys._getframe(2)
    while frame is not None:
        if LEASE_KEY in frame.f_builtins:
            return frame.f_builtins[LEASE_KEY]
        frame = frame.f_back
    return getattr(_loading, "lease", None)


def _reads_python_itself(path: Any, flags: int) -> bool:
    if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC) or not isinstance(path, (str, bytes)):
        return False
    return os.path.realpath(os.fsdecode(path)).startswith(PYTHON_FOLDERS)


def _guard(event: str, args: tuple) -> None:
    if event != "compile" and not event.startswith(REFUSED_ACTIONS):
        return
    lease = _lease_of_running_tool()
    if lease is None:
        return

    caller = sys._getframe(1).f_code.co_filename
    if event == "compile":
        source = args[0]
        if caller in CODE_GENERATORS or caller.startswith(IMPORT_SYSTEM) or source is None:
            return
        text = source.decode(errors="replace") if isinstance(source, bytes) else str(source)
        violations = validate_source(text.strip()).violations
        if violations:
            raise PermissionError(f"a forged tool tried to run a string as code: {violations[0].detail}")
        return

    if event == "open" and _reads_python_itself(args[0], args[2]):
        return
    if event != "open" and caller.startswith(IMPORT_SYSTEM):
        return
    if event.startswith("socket.") and lease == "network_read":
        return
    raise PermissionError(f"a forged tool may not use '{event}'")


sys.addaudithook(_guard)  # once per process; Python has no way to remove a hook again
