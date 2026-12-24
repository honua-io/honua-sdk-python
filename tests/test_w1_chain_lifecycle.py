"""Timeout and cancellation of a geoprocessing chain, on the real clients."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.geoprocessing import GeoprocessingJob, GeoprocessingTimeoutError, StorageLayerId

_BASE_URL = "https://gp.example.test"


def _interrupted() -> str:
    raise KeyboardInterrupt


@dataclass
class _JobServer:
    """One job whose status is whatever *status* returns, and which notes every cancellation."""

    status: Callable[[], str] = lambda: "running"
    dismiss_status: int = 200
    dismissed: list[str] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(201, json={"jobID": "job-1", "status": "accepted"})
        job_id = request.url.path.rsplit("/", 1)[-1]
        if request.method == "DELETE":
            self.dismissed.append(job_id)
            return httpx.Response(self.dismiss_status, json={"jobID": job_id, "status": "dismissed"})
        if job_id == "results":
            return httpx.Response(200, json={"outputFeatureLayer": {"value": {"type": "FeatureCollection", "features": []}}})
        return httpx.Response(200, json={"jobID": job_id, "status": self.status()})


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _client(server: _JobServer) -> HonuaClient:
    return HonuaClient(_BASE_URL, transport=httpx.MockTransport(server))


async def _cancel_a_waiting_chain(server: _JobServer, **run_options: bool) -> None:
    """Start a chain, cancel its task while it waits for the job, and expect the cancellation back."""
    is_waiting = asyncio.Event()

    def status() -> str:
        is_waiting.set()
        return "running"

    server.status = status
    async with AsyncHonuaClient(_BASE_URL, transport=httpx.MockTransport(server)) as client:
        run = asyncio.create_task(client.geoprocessing().chain(StorageLayerId(42)).buffer(10).run(**run_options))
        await is_waiting.wait()
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run


def test_the_timeout_must_be_positive() -> None:
    with _client(_JobServer()) as client, pytest.raises(ValueError, match="positive"):
        client.geoprocessing().chain(StorageLayerId(42)).buffer(10).run(timeout=0)


@pytest.mark.parametrize("dismiss_status", [200, 500])
def test_an_interrupted_chain_cancels_its_job_when_asked(dismiss_status: int) -> None:
    server = _JobServer(status=_interrupted, dismiss_status=dismiss_status)
    with _client(server) as client, pytest.raises(KeyboardInterrupt):
        client.geoprocessing().chain(StorageLayerId(42)).buffer(10).run(dismiss_on_cancel=True)
    assert set(server.dismissed) == {"job-1"}


def test_an_interrupted_chain_leaves_its_job_alone_by_default() -> None:
    server = _JobServer(status=_interrupted)
    with _client(server) as client, pytest.raises(KeyboardInterrupt):
        client.geoprocessing().chain(StorageLayerId(42)).buffer(10).run()
    assert server.dismissed == []


@pytest.mark.anyio
@pytest.mark.parametrize("dismiss_status", [200, 500])
async def test_a_cancelled_async_chain_cancels_its_job(dismiss_status: int) -> None:
    server = _JobServer(dismiss_status=dismiss_status)
    await _cancel_a_waiting_chain(server, dismiss_on_cancel=True)
    assert set(server.dismissed) == {"job-1"}


@pytest.mark.anyio
async def test_a_cancelled_async_chain_leaves_its_job_alone_when_told_to() -> None:
    server = _JobServer()
    await _cancel_a_waiting_chain(server, dismiss_on_cancel=False)
    assert server.dismissed == []


def test_a_chain_that_times_out_cancels_its_job_once_when_asked() -> None:
    server = _JobServer()
    with _client(server) as client, pytest.raises(GeoprocessingTimeoutError) as timed_out:
        client.geoprocessing().chain(StorageLayerId(42)).buffer(10).run(timeout=0.05, dismiss_on_cancel=True)
    assert timed_out.value.job_id == "job-1"
    assert server.dismissed == ["job-1"]


@dataclass
class _ClockAfterSubmission:
    """Shows 100 until the first job is submitted, and *seconds* more from then on."""

    seconds: float
    readings: int = 0

    def monotonic(self) -> float:
        self.readings += 1
        return 100.0 if self.readings <= 2 else 100.0 + self.seconds


def _run_with_submission_of(seconds: float, monkeypatch: pytest.MonkeyPatch) -> GeoprocessingJob:
    monkeypatch.setattr("honua_sdk._geoprocessing_chain_run.time", _ClockAfterSubmission(seconds))
    statuses = iter(["running", "successful"])
    with _client(_JobServer(status=lambda: next(statuses))) as client:
        return client.geoprocessing().chain(StorageLayerId(42)).buffer(10).run(timeout=10.0).last_job


def test_a_quick_submission_leaves_time_to_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_with_submission_of(8.0, monkeypatch).succeeded


def test_a_slow_submission_uses_up_the_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(GeoprocessingTimeoutError):
        _run_with_submission_of(11.0, monkeypatch)
