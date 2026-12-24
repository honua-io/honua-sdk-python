from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from _process_requests import refused_execution
from scripts.process_contract import contract

INTEGRATION_DIR = (Path(__file__).resolve().parent / "integration").resolve()
CONFORMANCE_DIR = (Path(__file__).resolve().parent / "conformance").resolve()
_OPT_IN_DIRS = (INTEGRATION_DIR, CONFORMANCE_DIR)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-integration",
        action="store_true",
        default=False,
        help=(
            "Run the opt-in live-server suites under tests/integration "
            "(staging smoke) and tests/conformance (shared-fixture conformance)."
        ),
    )
    parser.addoption(
        "--fail-on-skip",
        action="store_true",
        default=False,
        help="Fail the run when a test is skipped, for environments that have every optional library.",
    )


class _SkipsAreFailures:
    """List the tests that were skipped and fail the run when there are any."""

    def __init__(self) -> None:
        self.skipped: list[str] = []

    def _note(self, report: pytest.CollectReport | pytest.TestReport) -> None:
        if report.skipped and not hasattr(report, "wasxfail"):
            reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else report.longrepr
            self.skipped.append(f"{report.nodeid}: {reason}")

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        self._note(report)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self._note(report)

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        if self.skipped and session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None:
        if self.skipped:
            terminalreporter.section("skipped tests, refused by --fail-on-skip", red=True)
            for line in self.skipped:
                terminalreporter.write_line(line)


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--fail-on-skip"):
        config.pluginmanager.register(_SkipsAreFailures(), "skips-are-failures")


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool:
    path = Path(str(collection_path)).resolve()
    for opt_in_dir in _OPT_IN_DIRS:
        try:
            path.relative_to(opt_in_dir)
        except ValueError:
            continue
        return not config.getoption("--run-integration")
    return False


@pytest.fixture(autouse=True)
def _process_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse a process execution that the pinned server refuses, whichever mock server a test uses."""
    answer, answer_async = httpx.MockTransport.handle_request, httpx.MockTransport.handle_async_request

    def handle(transport: httpx.MockTransport, request: httpx.Request) -> httpx.Response:
        request.read()
        return refused_execution(request) or answer(transport, request)

    async def handle_async(transport: httpx.MockTransport, request: httpx.Request) -> httpx.Response:
        await request.aread()
        return refused_execution(request) or await answer_async(transport, request)

    monkeypatch.setattr(httpx.MockTransport, "handle_request", handle)
    monkeypatch.setattr(httpx.MockTransport, "handle_async_request", handle_async)


@pytest.fixture
def catalog_sink_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the offline server run ``sink.honua-layer`` for a client, which the pinned server does not."""
    names = ("batchId", "geometryColumn", "input", "keyFields", "layer", "loadMode", "schema", "targetSrid")
    inputs = {name: {"minOccurs": int(name in {"input", "layer"}), "schema": {"type": "string"}} for name in names}
    offered = {"jobControlOptions": ["async-execute"], "inputs": inputs, "outputs": ["outputFeatureLayer"]}
    monkeypatch.setitem(contract(), "sink.honua-layer", offered)
