"""Pytest fixtures for the honua-gp test suite."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

_LIVE_TESTS = Path(__file__).resolve().parent / "live"

# Ensure the sibling honua-sdk / honua-admin / honua-gp packages are on sys.path
# without requiring an editable install. The CI workflow uses pip install -e, but
# pytest invocations directly from the workspace need this shim. A live job tests
# the wheels in HONUA_SDK_INSTALL_ROOT, which the sources must not hide.
_WORKSPACE_ROOT = Path(__file__).resolve().parents[3]
for relative in ("packages/honua-sdk", "packages/honua-admin", "packages/honua-gp"):
    candidate = str(_WORKSPACE_ROOT / relative)
    if candidate not in sys.path and "HONUA_SDK_INSTALL_ROOT" not in os.environ:
        sys.path.insert(0, candidate)


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """Collect the live tests, which need the server of ``HONUA_BASE_URL``, only when a run names them."""
    if not collection_path.resolve().is_relative_to(_LIVE_TESTS):
        return None
    named = (Path(argument.split("::")[0]).resolve() for argument in config.args)
    return None if any(path.is_relative_to(_LIVE_TESTS) for path in named) else True


@pytest.fixture(autouse=True)
def _isolated_audit_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    """Route audit JSONL into the test-temp directory."""

    audit_dir = tmp_path / "audit"
    monkeypatch.setenv("HONUA_GP_AUDIT_DIR", str(audit_dir))
    yield audit_dir


@pytest.fixture(autouse=True)
def _reset_session() -> Iterator[None]:
    """Reset module-global state between tests."""

    import honua_gp

    honua_gp.reset()
    yield
    honua_gp.reset()


@pytest.fixture(autouse=True)
def _server_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse every tool request that the pinned server refuses, whichever fake transport a test uses."""

    from eval._stub import refuse_undeclared_inputs
    from honua_gp import _process_jobs, _process_tools, _raster_tools

    def submit(processes: Any, process_id: str, inputs: Mapping[str, Any], **options: Any) -> Any:
        refuse_undeclared_inputs(process_id, inputs)
        return _process_jobs.submit_and_wait(processes, process_id, inputs, **options)

    monkeypatch.setattr(_process_tools, "submit_and_wait", submit)
    monkeypatch.setattr(_raster_tools, "submit_and_wait", submit)


@pytest.fixture
def stub_clients() -> Any:
    """Install the eval stub clients and return them for assertions."""

    import honua_gp
    from eval._stub import StubHonuaClient, _StubAdminClient

    client = StubHonuaClient()
    admin = _StubAdminClient()
    honua_gp.configure(client=client, admin_client=admin)
    honua_gp.env.workspace = "honua://services/test_service"
    return client, admin
