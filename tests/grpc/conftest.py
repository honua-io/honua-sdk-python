"""Opt-in interoperability of the gRPC client with the pinned server."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

START_SERVER = Path(__file__).resolve().parents[2] / "conformance" / "start-server.sh"


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool:
    return collection_path.name == "test_server_interop.py" and not config.getoption("--run-integration")


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


@pytest.fixture(scope="module")
def grpc_target(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Start the pinned server in its own project and give the address of its gRPC listener."""
    state = tmp_path_factory.mktemp("grpc-interop")
    environment = {
        **os.environ,
        "COMPOSE_PROJECT_NAME": f"grpc-interop-{uuid.uuid4().hex[:12]}",
        "HONUA_SERVER_IMAGE": "",
        "HONUA_SERVER_SEED_REF": "",
        "HONUA_SERVER_PORT": str(_free_port()),
        "HONUA_SERVER_STATE_DIR": str(state),
    }
    bash = shutil.which("bash")
    assert bash is not None

    def run(command: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 -- the repository's own script, no shell expansion
            [bash, str(START_SERVER), command], env=environment, capture_output=True, text=True, timeout=1200,
            check=False,
        )

    started = run("start")
    try:
        assert started.returncode == 0, started.stdout + started.stderr
        settings = dict(line.split("=", 1) for line in (state / "server.env").read_text().splitlines())
        yield settings["HONUA_GRPC_TARGET"]
    finally:
        (state / "server.log").write_text(run("logs").stdout)
        stopped = run("stop")
        if started.returncode == 0:
            assert stopped.returncode == 0, stopped.stdout + stopped.stderr
