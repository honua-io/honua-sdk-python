"""Unit tests for admin transfer models, validation, and codec helpers."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_admin import (
    DatasetImportRequest,
    ExportAcceptedResponse,
    ExportJobStatus,
    FileImportSource,
    ImportJobStatus,
    LayerExportRequest,
    TransferPollOptions,
    TransferRequestOptions,
    UrlImportSource,
)
from honua_admin._export_sink import ExportStreamSink
from honua_admin._transfer_codec import (
    build_layer_export_path_and_params,
    build_multipart_import_fields,
    build_url_import_payload,
    next_poll_delay,
    parse_content_disposition_filename,
    parse_import_response,
    poll_deadline,
    read_file_import_source,
    require_non_empty_id,
    resolve_export_download_url,
)
from honua_admin._transfer_models import parse_transfer_state
from honua_sdk.errors import HonuaError, HonuaTimeoutError


def test_parse_transfer_state_accepts_ints_and_strings() -> None:
    assert parse_transfer_state(0) == "queued"
    assert parse_transfer_state(1) == "processing"
    assert parse_transfer_state(2) == "completed"
    assert parse_transfer_state(3) == "failed"
    assert parse_transfer_state(4) == "cancelled"
    assert parse_transfer_state("Completed") == "completed"
    assert parse_transfer_state("canceled") == "cancelled"
    with pytest.raises(ValueError, match="Unrecognized operation status"):
        parse_transfer_state(99)
    with pytest.raises(ValueError, match="Unrecognized operation status"):
        parse_transfer_state(True)


def test_model_validation_guards() -> None:
    with pytest.raises(ValueError, match="poll_interval"):
        TransferPollOptions(poll_interval=-1.0)
    with pytest.raises(ValueError, match="timeout"):
        TransferPollOptions(timeout=0.0)
    with pytest.raises(ValueError, match="max_bytes"):
        TransferRequestOptions(max_bytes=0)
    with pytest.raises(ValueError, match="source_url"):
        UrlImportSource(source_url="   ")
    with pytest.raises(ValueError, match="table_name"):
        DatasetImportRequest(source=UrlImportSource("https://example.com/a.gpkg"), table_name=" ")
    with pytest.raises(ValueError, match="service_name"):
        LayerExportRequest(service_name="", layer_index=0, format="csv")
    with pytest.raises(ValueError, match="layer_index"):
        LayerExportRequest(service_name="svc", layer_index=-1, format="csv")
    with pytest.raises(ValueError, match="format"):
        LayerExportRequest(service_name="svc", layer_index=0, format=" ")
    with pytest.raises(ValueError, match="max_bytes"):
        LayerExportRequest(service_name="svc", layer_index=0, format="csv", max_bytes=False)
    with pytest.raises(ValueError, match="job_id"):
        require_non_empty_id("  ", "job_id")


def test_read_file_import_source_variants(tmp_path: Path) -> None:
    sample = tmp_path / "roads.gpkg"
    sample.write_bytes(b"gpkg-data")
    assert read_file_import_source(FileImportSource(sample)) == (
        "roads.gpkg",
        b"gpkg-data",
        "application/octet-stream",
    )
    assert read_file_import_source(FileImportSource(io.BytesIO(b"abc"), filename="a.csv")) == (
        "a.csv",
        b"abc",
        "application/octet-stream",
    )
    with pytest.raises(TypeError, match="binary bytes"):
        read_file_import_source(FileImportSource(io.StringIO("text"), filename="a.csv"))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="filename"):
        read_file_import_source(FileImportSource(b"abc", filename=None))
    with pytest.raises(ValueError, match="empty"):
        read_file_import_source(FileImportSource(b"", filename="a.csv"))


def test_import_builders_and_parsers() -> None:
    req = DatasetImportRequest(
        source=FileImportSource(b"data", filename="roads.gpkg"),
        table_name="roads",
        target_schema="ops",
        source_srid=4326,
        source_layer="main",
        target_srid=3857,
        datum_transformation_wkid=1188,
        datum_transformation_name="NAD83",
        coordinate_epoch=2025.0,
        overwrite_existing=True,
        force_background=True,
        track_progress=True,
        upload_id="up-1",
    )
    fields = build_multipart_import_fields(req)
    assert fields["TableName"] == "roads"
    assert fields["TargetSchema"] == "ops"
    assert fields["SourceSrid"] == "4326"
    assert fields["SourceLayer"] == "main"
    assert fields["TargetSrid"] == "3857"
    assert fields["DatumTransformationWkid"] == "1188"
    assert fields["DatumTransformationName"] == "NAD83"
    assert fields["CoordinateEpoch"] == "2025.0"
    assert fields["LoadMode"] == "Replace"
    assert fields["ForceBackground"] == "true"
    assert fields["TrackProgress"] == "true"
    assert fields["UploadId"] == "up-1"

    with pytest.raises(TypeError, match="UrlImportSource"):
        build_url_import_payload(req)

    url_req = DatasetImportRequest(
        source=UrlImportSource("https://cdn.example/roads.parquet", filename="roads.parquet"),
        table_name="roads",
        target_schema="ops",
        source_srid=4326,
        target_srid=3857,
        datum_transformation_wkid=1188,
        datum_transformation_name="NAD83",
        coordinate_epoch=2025.0,
        overwrite_existing=True,
        force_background=True,
        track_progress=True,
    )
    body = build_url_import_payload(url_req)
    assert body["sourceUrl"] == "https://cdn.example/roads.parquet"
    assert body["fileName"] == "roads.parquet"
    assert body["tableName"] == "roads"
    assert body["loadMode"] == "Replace"
    assert body["forceBackground"] is True
    assert body["trackProgress"] is True

    with pytest.raises(HonuaError, match="Expected JSON object"):
        parse_import_response(200, "not-a-dict")


def test_export_path_bbox_out_fields_and_headers() -> None:
    req = LayerExportRequest(
        service_name="my svc/1",
        layer_index=2,
        format="geoparquet",
        where="status = 'open'",
        bbox=(-122.5, 37.7, -122.3, 37.8),
        out_fields=["id", "name"],
        out_sr=4326,
    )
    path, params = build_layer_export_path_and_params(req)
    assert path == "/api/v1/admin/services/my%20svc%2F1/layers/2/export"
    assert params == {
        "format": "geoparquet",
        "where": "status = 'open'",
        "bbox": "-122.5,37.7,-122.3,37.8",
        "outFields": "id,name",
        "outSR": "4326",
    }
    _, params_str = build_layer_export_path_and_params(
        LayerExportRequest(service_name="s", layer_index=0, format="csv", bbox="0,0,1,1", out_fields="a,b")
    )
    assert params_str["bbox"] == "0,0,1,1"
    assert params_str["outFields"] == "a,b"

    for bad_bbox in ("  ", (0.0, 0.0, 1.0), (1.0, 0.0, 1.0, 2.0), (0.0, float("nan"), 1.0, 2.0)):
        with pytest.raises(ValueError, match="bbox"):
            build_layer_export_path_and_params(
                LayerExportRequest(service_name="s", layer_index=0, format="csv", bbox=bad_bbox)  # type: ignore[arg-type]
            )
    with pytest.raises(ValueError, match="out_sr"):
        build_layer_export_path_and_params(
            LayerExportRequest(service_name="s", layer_index=0, format="csv", out_sr=True)
        )
    assert parse_content_disposition_filename(None) is None
    assert parse_content_disposition_filename('attachment; filename="../../roads.gpkg"') == "roads.gpkg"
    assert parse_content_disposition_filename("inline") is None


def test_resolve_export_download_url_and_sink(tmp_path: Path) -> None:
    base = httpx.URL("https://admin.honua.io/prefix/")
    resolved, same = resolve_export_download_url("/downloads/file.csv", base)
    assert same is True
    assert str(resolved) == "https://admin.honua.io/prefix/downloads/file.csv"

    resolved_same, same_abs = resolve_export_download_url("https://admin.honua.io/x.csv", base)
    assert same_abs is True
    assert str(resolved_same) == "https://admin.honua.io/x.csv"

    resolved_s3, same_s3 = resolve_export_download_url("https://s3.example.com/a.zip?sig=1", base)
    assert same_s3 is False
    assert str(resolved_s3) == "https://s3.example.com/a.zip?sig=1"

    resolved_loop, same_loop = resolve_export_download_url("http://127.0.0.1:9000/a.zip", base)
    assert same_loop is False
    assert str(resolved_loop) == "http://127.0.0.1:9000/a.zip"

    with pytest.raises(HonuaError, match="protocol-relative"):
        resolve_export_download_url("//evil.example/a.zip", base)
    with pytest.raises(HonuaError, match="Unsupported"):
        resolve_export_download_url("ftp://files.example/a.zip", base)
    with pytest.raises(HonuaError, match="insecure"):
        resolve_export_download_url("http://s3.example.com/a.zip", base)
    with pytest.raises(HonuaError, match="approved_download_origins"):
        resolve_export_download_url(
            "https://other.example/a.zip",
            base,
            approved_origins=("https://s3.example.com",),
        )

    assert poll_deadline(None) is None
    assert next_poll_delay(None, 0.25, "job") == 0.25
    with pytest.raises(HonuaTimeoutError, match="Timed out"):
        next_poll_delay(0.0, 0.25, "job")

    out_path = tmp_path / "nested" / "out.csv"
    with pytest.raises(HonuaError, match="limit"), ExportStreamSink(out_path, max_bytes=3) as sink:
        sink.write(b"")
        sink.write(b"ab")
        sink.write(b"cd")
    assert not out_path.exists()
    with pytest.raises(ValueError, match="max_bytes"):
        ExportStreamSink(None, max_bytes=0)


def test_job_status_models_from_dict() -> None:
    imp = ImportJobStatus.from_dict(
        {
            "jobId": "imp-1",
            "status": 2,
            "tableName": "roads",
            "format": "GeoPackage",
            "featuresProcessed": 42,
            "estimatedTotalFeatures": 42,
            "percentComplete": 100.0,
            "schema": "honua_data",
            "physicalTableName": "imported_roads",
            "connectionId": "conn-1",
            "publishedLayerId": 7,
            "warnings": ["minor"],
        }
    )
    assert imp.is_terminal and imp.succeeded
    receipt = imp.to_receipt()
    assert receipt is not None
    assert receipt.connection_id == "conn-1"
    assert receipt.feature_count == 42

    layer_zero = ImportJobStatus.from_dict(
        {"jobId": "imp-0", "status": 2, "tableName": "t0", "format": "GeoPackage", "publishedLayerId": 0}
    )
    assert layer_zero.published_layer_id == 0
    zero_receipt = layer_zero.to_receipt()
    assert zero_receipt is not None and zero_receipt.published_layer_id == 0

    pending = ImportJobStatus.from_dict({"jobId": "imp-2", "status": "Processing", "tableName": "t", "format": 0})
    assert not pending.is_terminal
    assert pending.to_receipt() is None

    exp = ExportJobStatus.from_dict(
        {
            "JobId": "exp-1",
            "Status": 2,
            "Format": "geoparquet",
            "ServiceName": "transport",
            "ServiceLayerIndex": 0,
            "TotalFeatures": 60000,
            "ProcessedFeatures": 60000,
            "OutputSizeBytes": 12345,
            "DownloadUrl": "https://cdn.example/exp-1.parquet",
            "Warnings": ["clipped"],
        }
    )
    assert exp.is_terminal and exp.succeeded
    assert exp.service_layer_index == 0
    assert exp.download_url == "https://cdn.example/exp-1.parquet"

    acc = ExportAcceptedResponse.from_dict(
        {"operationId": "op-1", "message": "queued", "totalFeatures": 60000, "statusUrl": "/api/v1/admin/operations/op-1"}
    )
    assert acc.operation_id == "op-1" and acc.total_features == 60000
    dummy: dict[str, Any] = {"jobId": "e", "status": "Failed", "errorMessage": "boom", "warnings": "bad"}
    failed = ExportJobStatus.from_dict(dummy)
    assert failed.is_terminal and not failed.succeeded and failed.warnings == ()


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_transfer_transport_errors_and_request_options(mode: str) -> None:
    import asyncio

    from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
    from honua_sdk.errors import HonuaTransportError

    def run(handler: Any, call: Any) -> Any:
        transport = httpx.MockTransport(handler)
        if mode == "async":
            async def _go() -> Any:
                async with AsyncHonuaAdminClient("https://admin.honua.io/", transport=transport, max_retries=0) as c:
                    return await call(c)
            return asyncio.run(_go())
        with HonuaAdminClient("https://admin.honua.io/", transport=transport, max_retries=0) as c:
            return call(c)

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down", request=request)

    req = LayerExportRequest(service_name="s", layer_index=0, format="csv")
    with pytest.raises(HonuaTransportError):
        run(boom, lambda c: c.export_layer(req))
    with pytest.raises(HonuaTransportError):
        run(boom, lambda c: c.download_export("/downloads/a.csv"))
    with pytest.raises(HonuaTransportError):
        run(boom, lambda c: c.download_export("https://s3.example.com/a.csv"))

    def header_check(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Trace"] == "t-1"
        return httpx.Response(200, json={"jobId": "j1", "status": 2, "tableName": "t", "format": 0})

    opts = TransferRequestOptions(timeout=5.0, extra_headers={"X-Trace": "t-1"})
    assert run(header_check, lambda c: c.get_import_job("j1", request_options=opts)).succeeded
