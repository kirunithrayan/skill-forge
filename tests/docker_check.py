"""Shared by the Docker tests: the sandbox must never leave a container behind."""

import os
from contextlib import closing

import docker

from docker_sandbox.runner import OWNER_LABEL


def assert_no_leftover_containers() -> None:
    # Only the containers of this test process count: others may be running at the same
    # time, for example because the dashboard is forging a tool.
    mine = {"label": f"{OWNER_LABEL}={os.getpid()}"}
    with closing(docker.from_env()) as client:
        assert client.containers.list(all=True, filters=mine) == []
