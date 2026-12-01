"""Unit tests for Wave 1 geoprocessing chain timeout and cancellation lifecycle."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from honua_sdk._geoprocessing_chain import AsyncGeoprocessingChain, GeoprocessingChain, initial_chain_state
from honua_sdk._geoprocessing_lifecycle import ExecutionOptions, WaitOptions
from honua_sdk.geoprocessing import GeoprocessingJob, LayerReference


def test_geoprocessing_chain_run_timeout_and_dismiss_on_cancel_sync() -> None:
    dismissed: list[str] = []
    waits: list[WaitOptions] = []

    class _FakeGp:
        def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
            return terminal

        def submit_request(self, process_id: str, inputs: Any, options: Any = None) -> GeoprocessingJob:
            return GeoprocessingJob(job_id="job-1", status="running", process_id=process_id)

        def wait_for_job(self, job: GeoprocessingJob | str, options: WaitOptions | None = None) -> GeoprocessingJob:
            assert options is not None
            waits.append(options)
            raise KeyboardInterrupt

        def dismiss(self, job_id: str) -> None:
            dismissed.append(job_id)

        def results(self, job_id: Any) -> dict[str, Any]:
            return {}

    chain = GeoprocessingChain(_FakeGp(), initial_chain_state(LayerReference.from_catalog_layer(42), None)).buffer(10)
    with pytest.raises(ValueError, match="positive"):
        chain.run(timeout=0)
    with pytest.raises(KeyboardInterrupt):
        chain.run(timeout=5.0, dismiss_on_cancel=True)
    assert dismissed == ["job-1"]
    assert waits[0].timeout is not None and waits[0].timeout <= 5.0
    assert waits[0].dismiss_on_timeout is True


@pytest.mark.anyio
async def test_geoprocessing_chain_run_dismiss_on_cancel_async() -> None:
    dismissed: list[str] = []

    class _FakeAsyncGp:
        def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
            return terminal

        async def submit_request(self, process_id: str, inputs: Any, options: Any = None) -> GeoprocessingJob:
            return GeoprocessingJob(job_id="async-job-1", status="running", process_id=process_id)

        async def wait_for_job(self, job: GeoprocessingJob | str, options: WaitOptions | None = None) -> GeoprocessingJob:
            raise asyncio.CancelledError

        async def dismiss(self, job_id: str) -> None:
            dismissed.append(job_id)

        async def results(self, job_id: Any) -> dict[str, Any]:
            return {}

    chain = AsyncGeoprocessingChain(
        _FakeAsyncGp(), initial_chain_state(LayerReference.from_catalog_layer(42), None)
    ).buffer(10)
    with pytest.raises(asyncio.CancelledError):
        await chain.run(timeout=5.0, dismiss_on_cancel=True)
    assert dismissed == ["async-job-1"]


def test_geoprocessing_chain_dismiss_error_never_masks_cancel_sync() -> None:
    class _FailingDismissGp:
        def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
            return terminal

        def submit_request(self, process_id: str, inputs: Any, options: Any = None) -> GeoprocessingJob:
            return GeoprocessingJob(job_id="job-err", status="running", process_id=process_id)

        def wait_for_job(self, job: GeoprocessingJob | str, options: WaitOptions | None = None) -> GeoprocessingJob:
            raise KeyboardInterrupt

        def dismiss(self, job_id: str) -> None:
            raise RuntimeError("dismiss failed")

        def results(self, job_id: Any) -> dict[str, Any]:
            return {}

    chain = GeoprocessingChain(_FailingDismissGp(), initial_chain_state(LayerReference.from_catalog_layer(42), None)).buffer(10)
    with pytest.raises(KeyboardInterrupt):
        chain.run(dismiss_on_cancel=True)


@pytest.mark.anyio
async def test_geoprocessing_chain_dismiss_error_never_masks_cancel_async() -> None:
    class _FailingDismissAsyncGp:
        def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
            return terminal

        async def submit_request(self, process_id: str, inputs: Any, options: Any = None) -> GeoprocessingJob:
            return GeoprocessingJob(job_id="async-err", status="running", process_id=process_id)

        async def wait_for_job(self, job: GeoprocessingJob | str, options: WaitOptions | None = None) -> GeoprocessingJob:
            raise asyncio.CancelledError

        async def dismiss(self, job_id: str) -> None:
            raise RuntimeError("dismiss failed")

        async def results(self, job_id: Any) -> dict[str, Any]:
            return {}

    chain = AsyncGeoprocessingChain(
        _FailingDismissAsyncGp(), initial_chain_state(LayerReference.from_catalog_layer(42), None)
    ).buffer(10)
    with pytest.raises(asyncio.CancelledError):
        await chain.run(dismiss_on_cancel=True)


def test_geoprocessing_chain_charges_submission_time_to_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [100.0]
    monkeypatch.setattr("honua_sdk._geoprocessing_chain.time.monotonic", lambda: clock[0])
    seen_waits: list[WaitOptions] = []

    class _SlowSubmitGp:
        def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
            return terminal

        def submit_request(self, process_id: str, inputs: Any, options: Any = None) -> GeoprocessingJob:
            clock[0] += 8.0
            return GeoprocessingJob(job_id="j1", status="running", process_id=process_id)

        def wait_for_job(self, job: GeoprocessingJob | str, options: WaitOptions | None = None) -> GeoprocessingJob:
            assert options is not None
            seen_waits.append(options)
            return GeoprocessingJob(job_id="j1", status="successful", process_id="analytics.buffer-aggregate")

        def results(self, job_id: Any) -> dict[str, Any]:
            return {"ok": True}

    chain = GeoprocessingChain(_SlowSubmitGp(), initial_chain_state(LayerReference.from_catalog_layer(42), None)).buffer(10)
    chain.run(timeout=10.0)
    assert seen_waits[0].timeout == pytest.approx(2.0)
