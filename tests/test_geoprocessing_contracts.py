"""Contract tests for GP idempotency, truthful cancellation, and client timeouts."""

from __future__ import annotations

import base64
import inspect
import json
from collections.abc import Mapping
from typing import Any

import httpx
import pytest

from _process_requests import AREA_INPUTS, BUFFER_INPUTS
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import FailureKind, HonuaError, HonuaHttpError, HonuaTimeoutError
from honua_sdk.geoprocessing import (
    CrsReference,
    ExecutionOptions,
    GeoprocessingJobError,
    GeoprocessingTimeoutError,
    LayerDestination,
    LayerReference,
    SubmissionOptions,
    WaitOptions,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _status(job_id: str, status: str, process_id: str = "analytics.buffer-aggregate") -> dict[str, Any]:
    return {"jobID": job_id, "status": status, "processID": process_id, "type": "process"}


def _encode_sink_receipt_uri(payload: Mapping[str, Any]) -> str:
    encoded = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    return f"data:application/json;base64,{encoded}"


def test_ambiguous_submit_failure_never_duplicates_post_and_idempotent_replay_recovers() -> None:
    attempts = {"post": 0}
    seen_keys: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["post"] += 1
        seen_keys.append(request.headers.get("Idempotency-Key"))
        if attempts["post"] == 1:
            raise httpx.ReadTimeout("connection dropped after server accepted request", request=request)
        return httpx.Response(201, json=_status("job-idem-1", "running"))

    with HonuaClient(
        "https://gp.example.test", api_key="k", max_retries=3, transport=httpx.MockTransport(handler)
    ) as client:
        gp = client.geoprocessing()
        opts = SubmissionOptions(idempotency_key="stable-key-123")
        with pytest.raises(HonuaTimeoutError):
            gp.submit_request("analytics.buffer-aggregate", {"layerId": "1", "distance": "50"}, opts)
        assert attempts["post"] == 1

        recovered = gp.submit_request("analytics.buffer-aggregate", {"layerId": "1", "distance": "50"}, opts)
        assert recovered.job_id == "job-idem-1"
        assert attempts["post"] == 2
        assert seen_keys == ["stable-key-123", "stable-key-123"]


@pytest.mark.anyio
async def test_async_idempotency_conflict_preserves_machine_readable_receipt() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Idempotency-Key") == "reused-key"
        return httpx.Response(
            409,
            headers={"X-Correlation-ID": "corr-idem"},
            json={
                "type": "about:blank",
                "title": "Conflict",
                "status": 409,
                "code": "idempotency_conflict",
                "detail": "Idempotency-Key was reused with different inputs.",
            },
        )

    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(HonuaHttpError) as exc:
            await client.geoprocessing().submit_request(
                "analytics.buffer-aggregate",
                {"layerId": "1", "distance": "999"},
                SubmissionOptions(idempotency_key="reused-key"),
            )

    assert exc.value.status_code == 409
    assert exc.value.receipt.kind is FailureKind.CONFLICT
    assert exc.value.receipt.code == "idempotency_conflict"
    assert exc.value.receipt.correlation_id == "corr-idem"
    assert exc.value.receipt.retryable is False


def test_idempotency_key_validation_and_submit_plan_header() -> None:
    seen_headers: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(request.headers.get("Idempotency-Key"))
        return httpx.Response(201, json=_status("job-plan-1", "accepted", "honua-geoprocessing"))

    plan = {"planId": "p1", "steps": [{"stepId": "s1", "processId": "geometry.area", "inputs": AREA_INPUTS}]}
    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(handler)) as client:
        job = client.geoprocessing().submit_plan(plan, idempotency_key="  plan-key-1  ")
        assert job.job_id == "job-plan-1"
        assert seen_headers == ["plan-key-1"]

    with pytest.raises(ValueError, match="non-empty"):
        SubmissionOptions(idempotency_key="   ")
    with pytest.raises(ValueError, match="at most 512"):
        SubmissionOptions(idempotency_key="x" * 513)


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("answer", [{"success": False, "message": "no"}, {"error": {"code": 500, "message": "no"}}])
@pytest.mark.anyio
async def test_a_refused_dismissal_is_an_error(client_type: Any, answer: dict[str, Any]) -> None:
    client = client_type(
        "https://gp.example.test", transport=httpx.MockTransport(lambda _: httpx.Response(200, json=answer))
    )

    with pytest.raises(HonuaHttpError, match="no"):
        outcome = client.geoprocessing().dismiss_job("1")
        if inspect.isawaitable(outcome):
            await outcome


def test_dismiss_distinguishes_requested_202_from_confirmed_200_and_conflict_409() -> None:
    calls = {"delete": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE" and request.url.path.endswith("/job-async-cancel"):
            calls["delete"] += 1
            status_code, status = (202, "running") if calls["delete"] == 1 else (200, "dismissed")
            return httpx.Response(status_code, json=_status("job-async-cancel", status))
        if request.method == "DELETE" and request.url.path.endswith("/job-done"):
            return httpx.Response(
                409,
                headers={"X-Request-Id": "req-cancel"},
                json={"title": "Cannot dismiss completed job", "status": 409},
            )
        return httpx.Response(200, json=_status("job-async-cancel", "dismissed"))

    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(handler)) as client:
        gp = client.geoprocessing()
        requested = gp.dismiss_job("job-async-cancel")
        assert requested.is_requested is True and requested.is_confirmed is False and requested.http_status == 202
        assert gp.job("job-async-cancel").is_dismissed is True

        confirmed = gp.dismiss_job("job-async-cancel")
        assert confirmed.is_confirmed is True and confirmed.http_status == 200

        with pytest.raises(HonuaHttpError) as conflict:
            gp.dismiss_job("job-done")
        assert conflict.value.status_code == 409
        assert conflict.value.receipt.kind is FailureKind.CONFLICT
        assert conflict.value.receipt.correlation_id == "req-cancel"


@pytest.mark.anyio
async def test_async_cancel_racing_committed_sink_preserves_committed_receipt() -> None:
    receipt_doc = {
        "outputFeatureLayer": {
            "id": "sink-r1",
            "kind": "FeatureLayer",
            "type": "application/json",
            "href": _encode_sink_receipt_uri(
                {
                    "processId": "sink.honua-layer",
                    "schema": "public",
                    "layer": "target_layer",
                    "loadMode": "Append",
                    "batchId": "job-race",
                    "committed": True,
                    "featuresWritten": 5,
                    "featuresRejected": 0,
                }
            ),
        }
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            return httpx.Response(202, json=_status("job-race", "running", "sink.honua-layer"))
        if request.url.path.endswith("/results"):
            return httpx.Response(200, json=receipt_doc)
        return httpx.Response(200, json=_status("job-race", "successful", "sink.honua-layer"))

    async with AsyncHonuaClient("https://gp.example.test", transport=httpx.MockTransport(handler)) as client:
        gp = client.geoprocessing()
        assert (await gp.dismiss_job("job-race")).is_requested is True
        terminal = await gp.wait_for_job("job-race", WaitOptions(poll_interval=0.0, timeout=5.0))
        assert terminal.succeeded is True
        receipt = await gp.result_committed_sink(await gp.results(terminal))
        assert receipt.committed is True and receipt.features_written == 5


def test_wait_timeout_exposes_recoverable_job_identity_and_dismiss_outcome() -> None:
    deletes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            deletes.append(request.url.path)
            return httpx.Response(202, json=_status("job-slow", "running"))
        return httpx.Response(200, json=_status("job-slow", "running"))

    with HonuaClient("https://gp.example.test", transport=httpx.MockTransport(handler)) as client:
        gp = client.geoprocessing()
        with pytest.raises(GeoprocessingTimeoutError) as no_dismiss:
            gp.wait_for_job("job-slow", WaitOptions(poll_interval=0.0, timeout=0.0, dismiss_on_timeout=False))
        assert isinstance(no_dismiss.value, TimeoutError)
        assert no_dismiss.value.job_id == "job-slow"
        assert no_dismiss.value.cancellation_requested is False
        assert deletes == []

        with pytest.raises(GeoprocessingTimeoutError) as with_dismiss:
            gp.wait("job-slow", poll_interval=0.0, timeout=0.0)
        assert with_dismiss.value.cancellation_requested is True
        assert with_dismiss.value.dismiss_outcome is not None
        assert with_dismiss.value.dismiss_outcome.is_requested is True
        assert deletes == ["/ogc/processes/jobs/job-slow"]


def test_failed_geographic_crs_and_dismissed_job_receipts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(201, json=_status("job-geo-err", "accepted"))
        if request.url.path.endswith("/job-dis/results"):
            return httpx.Response(410, json={"title": "Job dismissed", "status": 410})
        if request.url.path.endswith("/job-dis"):
            return httpx.Response(200, json=_status("job-dis", "dismissed"))
        return httpx.Response(
            200,
            json={
                "jobID": "job-geo-err",
                "processID": "analytics.buffer-aggregate-managed",
                "status": "failed",
                "message": "Linear meter buffer requires a projected CRS, not EPSG:4326.",
                "code": "invalid_crs_units",
                "kind": "validation",
                "correlationId": "corr-crs-4326",
            },
        )

    with HonuaClient("https://api.example.test", transport=httpx.MockTransport(handler)) as client:
        gp = client.geoprocessing()
        with pytest.raises(GeoprocessingJobError, match="EPSG:4326") as exc:
            gp.execute(
                "analytics.buffer-aggregate-managed",
                LayerReference.from_geojson(
                    {"type": "FeatureCollection", "features": []}, crs=CrsReference.from_epsg(4326)
                ),
                parameters={"distance": 100, "unit": "meters"},
                poll_interval=0.0,
            )
        assert exc.value.job_id == "job-geo-err" and exc.value.job.is_failed is True
        assert exc.value.receipt is not None and exc.value.receipt.kind is FailureKind.VALIDATION

        dismissed = gp.job("job-dis")
        assert dismissed.is_dismissed is True
        with pytest.raises(HonuaHttpError) as res_err:
            gp.results(dismissed)
        assert res_err.value.status_code == 410 and res_err.value.receipt.retryable is False


def test_dismiss_malformed_and_timeout_cleanup_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            body = json.loads(request.content)
            assert body.get("outputs") == {"outputFeatureLayer": {"transmissionMode": "value"}}
            return httpx.Response(201, json=_status("job-o", "accepted"))
        if request.method == "DELETE" and request.url.path.endswith("/job-bad"):
            return httpx.Response(200, json=["not-a-dict"])
        if request.method == "DELETE" and request.url.path.endswith("/job-empty-id"):
            return httpx.Response(200, json={"status": "dismissed"})
        if request.method == "DELETE":
            return httpx.Response(503, json={"title": "Unavailable", "status": 503})
        return httpx.Response(200, json=_status("job-clean", "running"))

    with HonuaClient("https://api.example.test", transport=httpx.MockTransport(handler)) as client:
        gp = client.geoprocessing()
        job = gp.submit_request(
            "geometry.buffer",
            BUFFER_INPUTS,
            SubmissionOptions(outputs={"outputFeatureLayer": {"transmissionMode": "value"}}),
        )
        assert job.job_id == "job-o"
        with pytest.raises(HonuaError, match="JSON object"):
            gp.dismiss_job("job-bad")
        assert gp.dismiss_job("job-empty-id").job_id == "job-empty-id"
        assert gp._safe_dismiss("") is None
        with pytest.raises(GeoprocessingTimeoutError) as to_exc:
            gp.wait("job-clean", poll_interval=0.0, timeout=0.0)
        assert to_exc.value.cancellation_requested is True and to_exc.value.dismiss_outcome is None


@pytest.mark.anyio
@pytest.mark.usefixtures("catalog_sink_offered")
async def test_async_persist_failure_and_safe_dismiss_cleanup() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(201, json=_status("job-fail", "accepted", "sink.honua-layer"))
        if request.method == "DELETE":
            return httpx.Response(503, json={"title": "Unavailable", "status": 503})
        return httpx.Response(200, json=_status("job-fail", "failed", "sink.honua-layer"))

    dest = LayerDestination(layer="restricted_tbl", target_srid=3857)
    async with AsyncHonuaClient("https://api.example.test", transport=httpx.MockTransport(handler)) as aclient:
        agp = aclient.geoprocessing()
        assert await agp._safe_dismiss("") is None
        assert await agp._safe_dismiss("job-err") is None
        with pytest.raises(GeoprocessingJobError):
            await agp.persist_layer(
                LayerReference.from_geojson({"type": "FeatureCollection", "features": []}),
                dest,
                ExecutionOptions(wait=WaitOptions(poll_interval=0.0, timeout=5.0)),
            )
