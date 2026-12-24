"""What a geoprocessing call says about its job when something goes wrong."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from _gp_server import AT_ONCE, FEATURES, GpServer, Run, runner
from honua_sdk.errors import HonuaCapabilityNotSupportedError
from honua_sdk.geoprocessing import (
    ChainOptions,
    ExecutionOptions,
    GeoprocessingJobError,
    GeoprocessingPollError,
    LayerDestination,
    LayerReference,
    StorageLayerId,
)


@pytest.fixture(params=["sync", "async"])
def run(request: pytest.FixtureRequest) -> Run:
    return runner(request.param)


# Persisting on a server that offers no sink


@pytest.mark.parametrize(
    "call",
    [
        lambda gp: gp.persist_layer(LayerReference.from_geojson(FEATURES), _OUT),
        lambda gp: gp.submit_persist_layer(LayerReference.from_geojson(FEATURES), _OUT),
        lambda gp: gp.chain(StorageLayerId(1)).buffer(5).persist(_OUT).run(),
    ],
    ids=["persist_layer", "submit_persist_layer", "chain"],
)
def test_persisting_without_a_sink_says_what_is_missing(run: Run, call: Callable[[Any], Any]) -> None:
    server = GpServer()
    with pytest.raises(HonuaCapabilityNotSupportedError, match=r"sink\.honua-layer only inside its workflows"):
        run(server, call)
    assert [process for process, _inputs in server.sent if process != "sink.honua-layer"] == []


_OUT = LayerDestination(layer="parcels_out", target_srid=3857)


# Failures


_KEEP_GOING = ExecutionOptions(wait=AT_ONCE, raise_on_failure=False)


def test_a_failure_that_may_not_raise_returns_the_status_of_the_job(run: Run) -> None:
    server = GpServer(failing="overlay.clip")
    outcome = run(server, lambda gp: gp.clip(FEATURES, FEATURES, _KEEP_GOING))
    assert (outcome["jobID"], outcome["status"], outcome["message"]) == ("job-1", "failed", "Bad ring.")


def test_a_chain_that_may_not_raise_ends_with_the_failed_job(run: Run) -> None:
    server = GpServer(failing="overlay.clip")
    options = ChainOptions(execution=_KEEP_GOING)
    outcome = run(server, lambda gp: gp.chain(StorageLayerId(1), options).buffer(5).clip(FEATURES).dissolve().run())
    assert outcome.job_ids == ("job-1", "job-2")
    assert outcome.last_job.is_failed and outcome.results == {} and outcome.sink_receipt is None


@pytest.mark.usefixtures("catalog_sink_offered")
def test_a_failed_persist_always_raises(run: Run) -> None:
    server = GpServer(failing="sink.honua-layer")
    with pytest.raises(GeoprocessingJobError):
        run(server, lambda gp: gp.persist_layer(LayerReference.from_geojson(FEATURES), _OUT, _KEEP_GOING))


def test_a_status_that_cannot_be_read_keeps_the_job_id(run: Run) -> None:
    server = GpServer(status_error=503)
    with pytest.raises(GeoprocessingPollError, match="job-1") as unread:
        run(server, lambda gp: gp.buffer(StorageLayerId(1), 10))
    assert unread.value.job_id == "job-1" and unread.value.job.status == "accepted"


@pytest.mark.parametrize("call", [lambda gp: gp.buffer(StorageLayerId(1), 10), lambda gp: gp.chain(StorageLayerId(1)).buffer(10).run()])
def test_results_that_cannot_be_read_keep_the_job_id(run: Run, call: Any) -> None:
    with pytest.raises(GeoprocessingPollError, match="job-1") as unread:
        run(GpServer(results_error=503), call)
    assert unread.value.job_id == "job-1" and unread.value.job.succeeded


@pytest.mark.usefixtures("catalog_sink_offered")
def test_a_persist_whose_receipt_cannot_be_read_keeps_the_job_id(run: Run) -> None:
    with pytest.raises(GeoprocessingPollError, match="job-1") as unread:
        run(GpServer(results_error=503), lambda gp: gp.persist_layer(LayerReference.from_geojson(FEATURES), _OUT))
    assert unread.value.job_id == "job-1"


@pytest.mark.usefixtures("catalog_sink_offered")
@pytest.mark.parametrize(
    "call",
    [
        lambda gp: gp.persist_layer(LayerReference.from_geojson(FEATURES), _OUT),
        lambda gp: gp.chain(FEATURES).persist(_OUT).run(),
    ],
)
def test_a_stored_receipt_that_cannot_be_read_keeps_the_job_id(run: Run, call: Any) -> None:
    receipt = {"receipt": {"href": "/missing/receipt.json"}}
    server = GpServer(answers={"sink.honua-layer": receipt}, offers_sink=True)
    with pytest.raises(GeoprocessingPollError, match="job-1") as unread:
        run(server, call)
    assert unread.value.job_id == "job-1" and unread.value.job.succeeded


def test_a_chain_out_of_time_names_the_jobs_that_finished(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([0.0, 1.0, 1.0])
    monkeypatch.setattr("honua_sdk._geoprocessing_chain_run.time.monotonic", lambda: next(clock, 100.0))
    with pytest.raises(TimeoutError, match=r"before it submitted overlay\.clip\. Finished jobs: job-1\."):
        run(GpServer(), lambda gp: gp.chain(StorageLayerId(1)).buffer(5).clip(FEATURES).run(timeout=10.0))


@pytest.mark.usefixtures("catalog_sink_offered")
def test_a_committed_write_is_reported_after_the_deadline(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    receipt = {"processId": "sink.honua-layer", "committed": True, "featuresWritten": 1}

    @dataclass
    class _PersistThatOutlastsTheDeadline(GpServer):
        now: float = 0.0

        def __call__(self, request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/results") and self.last_process == "sink.honua-layer":
                self.now = 100.0
            return super().__call__(request)

        def monotonic(self) -> float:
            return self.now

    server = _PersistThatOutlastsTheDeadline(offers_sink=True, answers={"sink.honua-layer": {"receipt": {"value": receipt}}})
    monkeypatch.setattr("honua_sdk._geoprocessing_chain_run.time", server)
    outcome = run(server, lambda gp: gp.chain(StorageLayerId(1)).buffer(5).persist(_OUT).run(timeout=10.0))
    assert outcome.sink_receipt.committed
