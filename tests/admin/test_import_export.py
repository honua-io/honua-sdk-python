"""Wire-contract tests for admin dataset import and layer export (sync + async)."""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_admin import (
    AsyncHonuaAdminClient,
    DatasetImportRequest,
    FileImportSource,
    HonuaAdminClient,
    LayerExportRequest,
    TransferPollOptions,
    TransferRequestOptions,
    UrlImportSource,
)
from honua_sdk.errors import HonuaError, HonuaHttpError, HonuaTimeoutError


def _run_client(mode: str, handler: Callable[[httpx.Request], httpx.Response], call: Callable[[Any], Any]) -> Any:
    transport = httpx.MockTransport(handler)
    if mode == "async":
        async def _go() -> Any:
            async with AsyncHonuaAdminClient(
                "https://admin.honua.io/prefix/",
                api_key="secret-key",
                transport=transport,
                max_retries=0,
            ) as admin:
                return await call(admin)
        return asyncio.run(_go())
    with HonuaAdminClient(
        "https://admin.honua.io/prefix/",
        api_key="secret-key",
        transport=transport,
        max_retries=0,
    ) as admin:
        return call(admin)


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_import_dataset_multipart_sync_result(mode: str, tmp_path: Path) -> None:
    gpkg = tmp_path / "parcels.gpkg"
    gpkg.write_bytes(b"SQLite format 3\x00data")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.raw_path == b"/prefix/api/v1/admin/import/upload"
        assert request.headers["Idempotency-Key"] == "imp-key-1"
        body = request.content.decode("latin-1")
        assert 'name="TableName"' in body and "parcels" in body
        assert 'name="TargetSchema"' in body and "cadastre" in body
        assert 'name="SourceSrid"' in body and "4326" in body
        assert 'name="OverwriteExisting"' in body and "true" in body
        return httpx.Response(
            200,
            json={
                "success": True,
                "tableName": "parcels",
                "physicalTableName": "imported_parcels",
                "schema": "cadastre",
                "featureCount": 12,
                "format": "GeoPackage",
                "detectedSrid": 4326,
                "warnings": ["normalized"],
            },
        )

    req = DatasetImportRequest(
        source=FileImportSource(gpkg),
        table_name="parcels",
        target_schema="cadastre",
        source_srid=4326,
        overwrite_existing=True,
    )
    opts = TransferRequestOptions(idempotency_key="imp-key-1")
    outcome = _run_client(mode, handler, lambda c: c.import_dataset(req, request_options=opts))
    assert outcome.succeeded and outcome.is_terminal
    assert outcome.receipt is not None
    assert outcome.receipt.physical_table_name == "imported_parcels"
    assert outcome.receipt.schema == "cadastre"
    assert outcome.receipt.feature_count == 12
    assert outcome.warnings == ("normalized",)


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_import_dataset_sync_validation_failure(mode: str) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": False,
                "tableName": "bad",
                "format": "Csv",
                "errorCode": "INVALID_GEOMETRY",
                "errorMessage": "Malformed WKT",
                "validationErrors": [{"row": 3, "message": "bad polygon"}],
            },
        )

    req = DatasetImportRequest(source=FileImportSource(b"id,wkt\n1,BAD", filename="bad.csv"), table_name="bad")
    outcome = _run_client(mode, handler, lambda c: c.import_dataset(req))
    assert outcome.status == "failed" and not outcome.succeeded
    assert outcome.receipt is None
    assert outcome.error_code == "INVALID_GEOMETRY"
    assert outcome.error_message == "Malformed WKT"
    assert len(outcome.validation_errors) == 1


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_import_dataset_url_and_poll_until_completed(mode: str) -> None:
    polls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal polls
        if request.method == "POST":
            assert request.url.raw_path == b"/prefix/api/v1/admin/import/upload-url"
            payload = json.loads(request.content)
            assert payload["sourceUrl"] == "https://data.example/roads.parquet"
            assert payload["tableName"] == "roads"
            assert payload["forceBackground"] is True
            return httpx.Response(
                202,
                json={
                    "jobId": "job-77",
                    "message": "File queued for background processing",
                    "statusUrl": "/api/v1/admin/import/jobs/job-77",
                    "cancelUrl": "/api/v1/admin/import/jobs/job-77/cancel",
                },
            )
        assert request.method == "GET"
        assert request.url.raw_path == b"/prefix/api/v1/admin/import/jobs/job-77"
        polls += 1
        if polls == 1:
            return httpx.Response(200, json={"jobId": "job-77", "status": 1, "tableName": "roads", "format": "GeoParquet"})
        return httpx.Response(
            200,
            json={
                "jobId": "job-77",
                "status": 2,
                "tableName": "roads",
                "format": "GeoParquet",
                "featuresProcessed": 5000,
                "schema": "honua_data",
                "physicalTableName": "imported_roads",
                "connectionId": "conn-abc",
            },
        )

    req = DatasetImportRequest(
        source=UrlImportSource("https://data.example/roads.parquet"),
        table_name="roads",
        force_background=True,
    )
    poll = TransferPollOptions(poll_interval=0.0, timeout=5.0)
    outcome = _run_client(mode, handler, lambda c: c.import_dataset(req, poll=poll))
    assert polls == 2
    assert outcome.succeeded and outcome.job_id == "job-77"
    assert outcome.background is not None
    assert outcome.receipt is not None and outcome.receipt.connection_id == "conn-abc"


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_import_dataset_queued_no_poll_and_cancel(mode: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.raw_path.endswith(b"/upload-url"):
            return httpx.Response(
                202,
                json={
                    "jobId": "job-9",
                    "message": "queued",
                    "statusUrl": "/api/v1/admin/import/jobs/job-9",
                    "cancelUrl": "/api/v1/admin/import/jobs/job-9/cancel",
                },
            )
        assert request.url.raw_path == b"/prefix/api/v1/admin/import/jobs/job-9/cancel"
        return httpx.Response(200, json={"jobId": "job-9", "message": "Import job cancellation requested"})

    req = DatasetImportRequest(source=UrlImportSource("https://data.example/a.gpkg"), table_name="a")
    outcome = _run_client(mode, handler, lambda c: c.import_dataset(req))
    assert outcome.status == "queued" and not outcome.is_terminal and outcome.job_id == "job-9"

    cancelled = _run_client(mode, handler, lambda c: c.cancel_import_job("job-9"))
    assert cancelled.job_id == "job-9" and "cancellation" in cancelled.message


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_import_job_poll_timeout_and_bad_payload(mode: str) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jobId": "slow", "status": 1, "tableName": "t", "format": 0})

    with pytest.raises(HonuaTimeoutError):
        _run_client(
            mode,
            handler,
            lambda c: c.wait_for_import_job("slow", poll=TransferPollOptions(poll_interval=0.01, timeout=0.02)),
        )

    def bad_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=["not-an-object"])

    with pytest.raises(HonuaError, match="Expected JSON object"):
        _run_client(mode, bad_handler, lambda c: c.get_import_job("bad"))


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_export_layer_sync_stream_memory_path_and_filelike(mode: str, tmp_path: Path) -> None:
    payload = b"id,name\n1,alpha\n2,beta\n"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/prefix/api/v1/admin/services/parks/layers/0/export"
        assert request.url.params["format"] == "csv"
        assert request.url.params["where"] == "id > 0"
        assert request.url.params["outFields"] == "id,name"
        assert request.url.params["outSR"] == "4326"
        return httpx.Response(
            200,
            content=payload,
            headers={
                "Content-Type": "text/csv",
                "Content-Disposition": 'attachment; filename="parks_trails.csv"',
            },
        )

    req_mem = LayerExportRequest(
        service_name="parks", layer_index=0, format="csv", where="id > 0", out_fields=["id", "name"], out_sr=4326
    )
    res_mem = _run_client(mode, handler, lambda c: c.export_layer(req_mem))
    assert res_mem.succeeded and res_mem.content == payload
    assert res_mem.bytes_written == len(payload)
    assert res_mem.content_type == "text/csv"
    assert res_mem.filename == "parks_trails.csv"

    out_file = tmp_path / "trails.csv"
    req_file = LayerExportRequest(
        service_name="parks",
        layer_index=0,
        format="csv",
        where="id > 0",
        out_fields="id,name",
        out_sr=4326,
        destination=out_file,
    )
    res_file = _run_client(mode, handler, lambda c: c.export_layer(req_file))
    assert res_file.destination == out_file and res_file.content is None
    assert out_file.read_bytes() == payload

    sink = io.BytesIO()
    req_io = LayerExportRequest(
        service_name="parks",
        layer_index=0,
        format="csv",
        where="id > 0",
        out_fields="id,name",
        out_sr=4326,
        destination=sink,
    )
    res_io = _run_client(mode, handler, lambda c: c.export_layer(req_io))
    assert res_io.destination is None and sink.getvalue() == payload


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_export_layer_bounded_read_error_and_redirect(mode: str, tmp_path: Path) -> None:
    def too_big(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"0123456789")

    out_path = tmp_path / "overflow.bin"
    req_small = LayerExportRequest(service_name="s", layer_index=0, format="csv", destination=out_path, max_bytes=4)
    with pytest.raises(HonuaError, match="limit"):
        _run_client(mode, too_big, lambda c: c.export_layer(req_small))
    assert not out_path.exists()

    def http_err(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"title": "Bad Request", "detail": "Invalid format"})

    with pytest.raises(HonuaHttpError) as exc_info:
        _run_client(mode, http_err, lambda c: c.export_layer(req_small))
    assert exc_info.value.status_code == 400

    def redirect_resp(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example/file"})

    with pytest.raises(HonuaError, match="redirect"):
        _run_client(mode, redirect_resp, lambda c: c.export_layer(req_small))


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_export_layer_async_202_poll_and_off_origin_no_auth_leak(mode: str, tmp_path: Path) -> None:
    polls = 0
    saw_off_origin = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal polls, saw_off_origin
        if request.url.host == "storage.cloud.example":
            saw_off_origin = True
            assert "authorization" not in {k.lower() for k in request.headers}
            assert "x-api-key" not in {k.lower() for k in request.headers}
            return httpx.Response(
                200,
                content=b"PAR1parquet-bytes",
                headers={"Content-Type": "application/vnd.apache.parquet"},
            )
        assert request.headers["X-API-Key"] == "secret-key"
        if request.url.path.endswith("/export"):
            return httpx.Response(
                202,
                json={
                    "operationId": "exp-99",
                    "message": "Export queued for background processing.",
                    "totalFeatures": 75000,
                    "statusUrl": "/api/v1/admin/operations/exp-99",
                },
            )
        assert request.url.path == "/prefix/api/v1/admin/operations/exp-99"
        polls += 1
        if polls == 1:
            return httpx.Response(200, json={"jobId": "exp-99", "status": 1, "processedFeatures": 30000})
        return httpx.Response(
            200,
            json={
                "jobId": "exp-99",
                "status": 2,
                "format": "geoparquet",
                "serviceName": "roads",
                "serviceLayerIndex": 0,
                "totalFeatures": 75000,
                "processedFeatures": 75000,
                "outputSizeBytes": 17,
                "downloadUrl": "https://storage.cloud.example/exports/exp-99.parquet?sig=ok",
                "warnings": ["reprojected"],
            },
        )

    out_path = tmp_path / "roads.parquet"
    req = LayerExportRequest(service_name="roads", layer_index=0, format="geoparquet", destination=out_path)
    poll = TransferPollOptions(poll_interval=0.0, timeout=5.0)
    res = _run_client(mode, handler, lambda c: c.export_layer(req, poll=poll))
    assert saw_off_origin and polls == 2
    assert res.succeeded and res.accepted is not None and res.accepted.operation_id == "exp-99"
    assert res.job is not None and res.job.total_features == 75000
    assert res.warnings == ("reprojected",)
    assert out_path.read_bytes() == b"PAR1parquet-bytes"


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_export_layer_202_queued_failed_and_direct_download(mode: str) -> None:
    def queued_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/export"):
            return httpx.Response(
                202,
                json={"operationId": "exp-f", "message": "queued", "totalFeatures": 60000, "statusUrl": "/api/v1/admin/operations/exp-f"},
            )
        if request.url.path.endswith("/operations/exp-f"):
            return httpx.Response(200, json={"jobId": "exp-f", "status": 3, "errorMessage": "Export failed."})
        assert request.headers["X-API-Key"] == "secret-key"
        return httpx.Response(200, content=b"same-origin-zip", headers={"Content-Type": "application/zip"})

    req = LayerExportRequest(service_name="s", layer_index=0, format="shapefile")
    queued = _run_client(mode, queued_handler, lambda c: c.export_layer(req))
    assert queued.status == "queued" and not queued.is_terminal and queued.accepted is not None

    failed = _run_client(
        mode,
        queued_handler,
        lambda c: c.export_layer(req, poll=TransferPollOptions(poll_interval=0.0, timeout=5.0)),
    )
    assert failed.status == "failed" and not failed.succeeded and failed.error_message == "Export failed."

    direct = _run_client(
        mode,
        queued_handler,
        lambda c: c.download_export("/downloads/out.zip", request_options=TransferRequestOptions(max_bytes=64)),
    )
    assert direct.succeeded and direct.content == b"same-origin-zip"


_ROW_PROBLEM = {
    "type": "https://honua.io/problems/admin",
    "title": "Unprocessable Entity",
    "status": 422,
    "detail": "Every row failed validation.",
    "code": "import.all_rows_failed",
    "errors": [
        {
            "code": "import.geometry_missing",
            "severity": "error",
            "path": "/features/3",
            "message": "Feature has no geometry.",
            "fieldId": "geometry",
        },
        {"code": "import.warning", "severity": "warning", "message": "2 records were skipped."},
    ],
}


def _problem_response(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        422,
        content=json.dumps(_ROW_PROBLEM).encode(),
        headers={"content-type": "application/problem+json"},
    )


def _assert_import_problem(error: HonuaHttpError) -> None:
    assert error.status_code == 422
    assert error.message == "Every row failed validation."
    assert error.machine_code == "import.all_rows_failed"
    row, warning = error.field_errors
    assert (row.code, row.path, row.field_id, row.message) == (
        "import.geometry_missing",
        "/features/3",
        "geometry",
        "Feature has no geometry.",
    )
    assert (warning.code, warning.severity, warning.message) == (
        "import.warning",
        "warning",
        "2 records were skipped.",
    )


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_upload_file_refused_import_raises_with_code_rows_and_warnings(mode: str) -> None:
    with pytest.raises(HonuaHttpError) as raised:
        _run_client(
            mode,
            _problem_response,
            lambda c: c.upload_file(b'{"type":"FeatureCollection"}', filename="parcels.geojson", table_name="parcels"),
        )
    _assert_import_problem(raised.value)


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_import_dataset_refused_import_raises_with_code_rows_and_warnings(mode: str) -> None:
    req = DatasetImportRequest(source=FileImportSource(b"id,wkt\n1,BAD", filename="bad.csv"), table_name="bad")
    with pytest.raises(HonuaHttpError) as raised:
        _run_client(mode, _problem_response, lambda c: c.import_dataset(req))
    _assert_import_problem(raised.value)
