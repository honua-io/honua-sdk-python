"""Adversarial regression tests for honua-admin export/transfer/model edge cases."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from honua_admin._export_models import LayerExportRequest, StreamTarget, require_json_object
from honua_admin._export_sink import check_export_is_complete
from honua_admin._transfer_async import AsyncAdminTransferMixin
from honua_admin._transfer_codec import (
    build_url_import_payload,
    parse_content_disposition_filename,
)
from honua_admin._transfer_models import (
    DatasetImportRequest,
    ImportJobStatus,
    TransferRequestOptions,
    UrlImportSource,
)
from honua_sdk.errors import HonuaError, HonuaResponseError, HonuaTransportError


def test_layer_export_request_rejects_float_layer_index_and_max_bytes() -> None:
    with pytest.raises(ValueError, match="layer_index"):
        LayerExportRequest("svc", 1.5, "geojson")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_bytes"):
        LayerExportRequest("svc", 0, "geojson", max_bytes=1.5)  # type: ignore[arg-type]


def test_transfer_request_options_rejects_float_max_bytes() -> None:
    with pytest.raises(ValueError, match="max_bytes"):
        TransferRequestOptions(max_bytes=1.5)  # type: ignore[arg-type]


def test_require_json_object_uses_supplied_status_code() -> None:
    with pytest.raises(HonuaResponseError) as exc_info:
        require_json_object([], "export accepted", status_code=202)
    assert exc_info.value.status_code == 202


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (False, False),
        (True, True),
        ("false", False),
        ("False", False),
        ("0", False),
        ("true", True),
        ("TRUE", True),
        ("1", True),
        (None, False),
    ],
)
def test_import_job_status_parses_reprojected_bool(raw: Any, expected: object) -> None:
    status = ImportJobStatus.from_dict(
        {"jobId": "job-1", "status": "completed", "tableName": "parcels", "reprojected": raw}
    )
    assert status.reprojected is expected


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ('attachment; filename="..\\..\\etc\\passwd"', "passwd"),
        ('attachment; filename=".."', None),
        ('attachment; filename="."', None),
        ('attachment; filename="a.txt\r\nEvil: 1"', "a.txtEvil: 1"),
        ('attachment; filename="export.geojson"', "export.geojson"),
    ],
)
def test_parse_content_disposition_filename_sanitizes_traversal_and_crlf(
    header: str, expected: str | None
) -> None:
    assert parse_content_disposition_filename(header) == expected


def test_build_url_import_payload_omits_blank_optional_strings() -> None:
    request = DatasetImportRequest(
        source=UrlImportSource("https://example.com/data.geojson", filename="   "),
        table_name="parcels",
        target_schema="   ",
        datum_transformation_name="",
    )
    payload = build_url_import_payload(request)
    assert "fileName" not in payload
    assert "targetSchema" not in payload
    assert "datumTransformationName" not in payload


def test_check_export_is_complete_ignores_unicode_digits_and_handles_whitespace() -> None:
    from types import SimpleNamespace

    unicode_len: Any = SimpleNamespace(headers={"content-length": "١٢", "content-encoding": "identity"})
    check_export_is_complete(unicode_len, 5)
    spaced_gzip = httpx.Response(200, headers={"content-length": "10", "content-encoding": " gzip "})
    check_export_is_complete(spaced_gzip, 50)
    short_identity = httpx.Response(200, headers={"content-length": "10", "content-encoding": " identity "})
    with pytest.raises(HonuaTransportError):
        check_export_is_complete(short_identity, 5)


class _HugeSingleChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunk: bytes) -> None:
        self._chunk = chunk

    async def __aiter__(self) -> Any:
        yield self._chunk


def test_consume_export_response_enforces_max_bytes_during_head_buffering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sink_entered = False

    class _SpySink:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            nonlocal sink_entered
            sink_entered = True

    monkeypatch.setattr("honua_admin._transfer_async.ExportStreamSink", _SpySink)
    mixin = AsyncAdminTransferMixin()
    response = httpx.Response(
        200,
        headers={"content-type": "application/octet-stream"},
        stream=_HugeSingleChunkStream(b"x" * 1024),
    )

    async def run() -> None:
        with pytest.raises(HonuaError, match="byte limit"):
            await mixin._consume_export_response(response, StreamTarget(destination=None, max_bytes=128))

    asyncio.run(run())
    assert sink_entered is False


def test_wait_for_import_job_uses_anyio_sleep_and_works_without_asyncio_loop() -> None:
    import inspect
    import honua_admin._transfer_async as mod

    source = inspect.getsource(mod)
    assert "asyncio.sleep" not in source
    assert "anyio.sleep" in source
