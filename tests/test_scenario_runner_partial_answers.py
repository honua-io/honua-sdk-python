"""The scenario runner reports every value the server gives, also when the server refuses a part of the scenario."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator, Mapping
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conformance.scenario_runner import reads, writes
from conformance.scenario_runner.environment import ControlPort, Environment, ScenarioRun

from honua_sdk import HonuaCapabilityNotSupportedError, Query

ANSWERS = {
    "queries": {"group3": {"where": "category = 'c'"}},
    "layers": {"editable": {"firstRow": {"id": 1}}},
}
SCENARIOS = {"service": "s", "layers": [{"id": 1, "name": "points_50k"}, {"id": 2, "name": "editable"}]}
UNTOUCHED_ROW = {"objectid": 1, "name": "one", "status": "open", "priority": 3, "amount": 1.5, "details": '{"a": 1}'}
ROW_TO_DELETE = {**UNTOUCHED_ROW, "objectid": writes.DELETED_ID, "name": "two"}


class CountingSource:
    """A Layer that answers counts and refuses statistics and batches."""

    def query(self, query: Query) -> Any:
        if not (query.aggregation or {}).get("return_count_only"):
            raise HonuaCapabilityNotSupportedError("queryAggregate", "grpc")
        return SimpleNamespace(total_count=5 if query.where else 50)

    def apply_edits(self, **_edits: Any) -> Any:
        raise HonuaCapabilityNotSupportedError("applyEdits", "grpc")


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[ScenarioRun]:
    for steps in (reads, writes):
        monkeypatch.setattr(steps, "open_client", lambda _run: nullcontext())
        monkeypatch.setattr(steps, "open_layer", lambda *_address: CountingSource())
    yield ScenarioRun(Environment({}, ANSWERS, SCENARIOS), "grpc", {}, tmp_path)


def test_counts_are_reported_when_statistics_are_refused(run: ScenarioRun) -> None:
    with pytest.raises(HonuaCapabilityNotSupportedError):
        reads.count_and_aggregate(run)
    assert run.observations == {"count": 50, "filteredCount": 5}


def test_rows_are_reported_when_the_batch_is_refused(run: ScenarioRun, monkeypatch: pytest.MonkeyPatch) -> None:
    rows: list[Mapping[str, Any]] = [UNTOUCHED_ROW, ROW_TO_DELETE]
    monkeypatch.setattr(writes, "server_rows", lambda *_layer: rows)
    with pytest.raises(HonuaCapabilityNotSupportedError):
        writes.edit_receipts(run)
    assert run.observations == {
        "rowCount": 2,
        "updatedStatus": "open",
        "updatedName": "one",
        "updatedPriority": 3,
        "updatedAmount": 1.5,
        "updatedDetails": {"a": 1},
        "deletedRowCount": 1,
    }


@pytest.mark.parametrize(
    ("error", "observed"),
    [(None, {"readerLoaded": True}), (ImportError("no reader"), {"readerLoaded": False}), (ValueError("bad file"), {})],
)
def test_only_a_failed_import_says_that_a_reader_did_not_load(
    run: ScenarioRun, error: Exception | None, observed: Mapping[str, bool]
) -> None:
    with nullcontext() if error is None else pytest.raises(type(error)), run.loading_the_reader():
        if error is not None:
            raise error
    assert run.observations == observed


def test_only_a_2xx_answer_of_the_server_counts_as_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    def response(status: int | None, method: str = "POST", path: str = "/processes/buffer/execution") -> dict[str, Any]:
        return {"event": "response", "method": method, "path": path, "upstreamStatus": status}

    log = [
        {"event": "request", "method": "POST", "path": "/processes/buffer/execution"},
        response(201), response(200), response(400), response(None), response(200, method="GET"), response(200, path="/jobs"),
    ]
    monkeypatch.setattr(ControlPort, "log", lambda _self: log)
    assert ControlPort("http://proxy").accepted("POST", r"/execution$") == 2


def test_a_run_that_certifies_only_the_sdk_wheel_can_load_the_scenarios() -> None:
    program = "import sys; sys.modules['honua_gp'] = None; import conformance.scenario_runner.catalog"
    loaded = subprocess.run(  # noqa: S603 -- the interpreter of this test run with a fixed program
        [sys.executable, "-c", program], cwd=Path(__file__).parent, capture_output=True, text=True, check=False)
    assert loaded.returncode == 0, loaded.stderr
