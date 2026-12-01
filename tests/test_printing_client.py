"""Tests for PrintingClient / AsyncPrintingClient targeting Honua PrintingTools GPServer endpoints."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaError, HonuaHttpError, HonuaTransportError
from honua_sdk.models import ServiceAddress
from honua_sdk.protocols.printing import (
    AsyncPrintingClient,
    PrintDownloadOptions,
    PrintExportOptions,
    PrintingClient,
    PrintJobFailedError,
    PrintJobTimeoutError,
    PrintMapExportOptions,
    PrintMapExtent,
    PrintMapLayoutOptions,
    PrintMapOptions,
    PrintMapRequest,
    PrintOperationalLayer,
    PrintSpatialReference,
    PrintWaitOptions,
)

_BASE_PRINT_PREFIX = "/rest/services/Utilities/PrintingTools/GPServer"
_EXPORT_PATH = f"{_BASE_PRINT_PREFIX}/Export%20Web%20Map%20Task"
_TEMPLATES_PATH = f"{_BASE_PRINT_PREFIX}/Get%20Layout%20Templates%20Info%20Task"

_TASK_INFO_BODY: dict[str, Any] = {
    "name": "Export Web Map Task",
    "displayName": "Export Web Map",
    "parameters": [
        {
            "name": "Web_Map_as_JSON",
            "dataType": "GPString",
            "displayName": "Web Map as JSON",
            "direction": "esriGPParameterDirectionInput",
            "defaultValue": "",
        },
        {
            "name": "Format",
            "dataType": "GPString",
            "displayName": "Format",
            "direction": "esriGPParameterDirectionInput",
            "defaultValue": "PNG32",
            "choiceList": ["PDF", "PNG32", "JPG"],
        },
        {
            "name": "Layout_Template",
            "dataType": "GPString",
            "displayName": "Layout Template",
            "direction": "esriGPParameterDirectionInput",
            "defaultValue": "MAP_ONLY",
            "choiceList": ["MAP_ONLY", "Letter ANSI A Landscape"],
        },
        {
            "name": "Output_File",
            "dataType": "GPDataFile",
            "displayName": "Output File",
            "direction": "esriGPParameterDirectionOutput",
        },
    ],
}

_TEMPLATES_BODY: dict[str, Any] = {
    "results": [
        {
            "paramName": "Output_JSON",
            "dataType": "GPString",
            "value": [
                {
                    "layoutTemplate": "MAP_ONLY",
                    "pageSize": [8.5, 11.0],
                    "pageUnits": "inches",
                    "webMapFrameSize": [8.5, 11.0],
                    "layoutOptions": {
                        "titleText": {"type": "esriLayoutTextElement", "isVisible": False},
                        "legendOptions": {"type": "esriLayoutLegendElement", "isVisible": False},
                        "scaleBarOptions": {"type": "esriLayoutScaleBarElement", "isVisible": False},
                        "copyrightText": {"type": "esriLayoutTextElement", "isVisible": False},
                    },
                },
                {
                    "layoutTemplate": "Letter ANSI A Landscape",
                    "pageSize": [11.0, 8.5],
                    "pageUnits": "inches",
                    "webMapFrameSize": [10.0, 6.5],
                    "layoutOptions": {
                        "titleText": {"type": "esriLayoutTextElement", "isVisible": True},
                        "legendOptions": {"type": "esriLayoutLegendElement", "isVisible": True},
                        "scaleBarOptions": {"type": "esriLayoutScaleBarElement", "isVisible": True},
                        "copyrightText": {"type": "esriLayoutTextElement", "isVisible": True},
                    },
                },
            ],
        }
    ],
    "messages": [],
}

_SAMPLE_MAP = PrintMapRequest(
    map_options=PrintMapOptions(
        extent=PrintMapExtent(
            xmin=-122.5,
            ymin=37.7,
            xmax=-122.3,
            ymax=37.9,
            spatial_reference=PrintSpatialReference(wkid=4326, latest_wkid=4326),
        ),
        scale=25000.0,
        spatial_reference=PrintSpatialReference(wkt="GEOGCS[...]"),
    ),
    operational_layers=(
        PrintOperationalLayer(
            id="parcels-0",
            title="Parcels",
            url="/rest/services/parcels/FeatureServer/0",
            opacity=0.85,
            visibility=True,
        ),
    ),
    export_options=PrintMapExportOptions(dpi=150, output_size=(800, 600)),
    layout_options=PrintMapLayoutOptions(
        title_text="San Francisco",
        author_text="Honua",
        copyright_text="CC-BY",
        show_legend=True,
    ),
    base_map={"title": "Light"},
)


class _ChunkedSyncStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    def __iter__(self) -> Iterator[bytes]:
        yield from self._chunks


class _ChunkedAsyncStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


def _printing_handler(
    captured: list[tuple[str, str, dict[str, str]]],
    status_sequence: list[dict[str, Any]],
    *,
    async_stream: bool = False,
) -> Any:
    poll_idx = {"i": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode("utf-8")).items()} if request.content else {}
        captured.append((request.method, request.url.raw_path.decode("ascii"), form))
        path = request.url.raw_path.decode("ascii").split("?", 1)[0]
        if path == _EXPORT_PATH and request.method == "GET":
            return httpx.Response(200, json=_TASK_INFO_BODY)
        if path == f"{_TEMPLATES_PATH}/execute":
            return httpx.Response(200, json=_TEMPLATES_BODY)
        if path == f"{_EXPORT_PATH}/execute" and request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "paramName": "Output_File",
                            "dataType": "GPDataFile",
                            "value": {"url": "/temp/sync-output.png"},
                        }
                    ],
                    "messages": [{"type": "esriJobMessageTypeWarning", "description": "Basemap skipped"}],
                },
            )
        if path == f"{_EXPORT_PATH}/submitJob" and request.method == "POST":
            return httpx.Response(202, json={"jobId": "job-abc123", "jobStatus": "esriJobSubmitted"})
        if path == f"{_EXPORT_PATH}/jobs/job-abc123" and request.method == "GET":
            idx = min(poll_idx["i"], len(status_sequence) - 1)
            poll_idx["i"] += 1
            return httpx.Response(200, json=status_sequence[idx])
        if path == f"{_EXPORT_PATH}/jobs/job-abc123/results/Output_File":
            return httpx.Response(
                200,
                json={
                    "paramName": "Output_File",
                    "dataType": "GPDataFile",
                    "value": {"url": "/temp/job-abc123.pdf"},
                },
            )
        if path == "/temp/sync-output.png":
            return httpx.Response(
                200,
                content=b"\x89PNGdata",
                headers={"Content-Type": "image/png", "Content-Disposition": 'inline; filename="map.png"'},
            )
        if path == "/temp/job-abc123.pdf":
            return httpx.Response(200, content=b"%PDF-1.7\n...", headers={"Content-Type": "application/pdf"})
        if path == "/temp/huge.pdf":
            stream: Any = (
                _ChunkedAsyncStream([b"12345", b"67890"]) if async_stream else _ChunkedSyncStream([b"12345", b"67890"])
            )
            return httpx.Response(200, stream=stream, headers={"Content-Type": "application/pdf"})
        if path == "/temp/missing.pdf":
            return httpx.Response(404, json={"title": "Not Found", "detail": "Expired", "status": 404})
        if path == "/temp/boom.pdf":
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(404)

    return handler


def test_sync_printing_discovery_sync_export_async_lifecycle_and_download() -> None:
    captured: list[tuple[str, str, dict[str, str]]] = []
    statuses = [
        {
            "jobId": "job-abc123",
            "jobStatus": "esriJobSubmitted",
            "messages": [{"type": "esriJobMessageTypeInformative", "description": "Queued"}],
        },
        {
            "jobId": "job-abc123",
            "jobStatus": "esriJobExecuting",
            "messages": [{"type": "esriJobMessageTypeInformative", "description": "Rendering"}],
        },
        {
            "jobId": "job-abc123",
            "jobStatus": "esriJobSucceeded",
            "messages": [
                {"type": "esriJobMessageTypeInformative", "description": "Completed"},
                {"type": "esriJobMessageTypeWarning", "description": "Layer clipped"},
            ],
            "results": {"Output_File": {"paramUrl": "results/Output_File"}},
        },
    ]
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_printing_handler(captured, statuses))) as client:
        printing = PrintingClient(client)
        info = printing.task_info()
        assert info.name == "Export Web Map Task"
        assert info.display_name == "Export Web Map"
        assert info.formats == ("PDF", "PNG32", "JPG")
        assert info.layout_templates == ("MAP_ONLY", "Letter ANSI A Landscape")

        templates = printing.list_templates()
        assert len(templates) == 2
        assert templates[0].layout_template == "MAP_ONLY"
        assert templates[1].page_size == (11.0, 8.5)
        assert templates[1].map_frame_size == (10.0, 6.5)
        assert templates[1].layout_options is not None and templates[1].layout_options.title_text is not None
        assert templates[1].layout_options.title_text.is_visible is True

        sync_res = printing.export_map(
            _SAMPLE_MAP,
            PrintExportOptions(format="PNG32", layout_template="MAP_ONLY", mode="sync"),
        )
        assert sync_res.url == "/temp/sync-output.png"
        assert sync_res.messages[0].description == "Basemap skipped"
        wire_map = json.loads(captured[2][2]["Web_Map_as_JSON"])
        assert wire_map["mapOptions"]["extent"]["xmin"] == -122.5
        assert wire_map["mapOptions"]["extent"]["spatialReference"] == {"wkid": 4326, "latestWkid": 4326}
        assert wire_map["operationalLayers"][0]["id"] == "parcels-0"
        assert wire_map["exportOptions"] == {"dpi": 150, "outputSize": [800, 600]}
        assert wire_map["layoutOptions"]["titleText"] == "San Francisco"
        assert wire_map["baseMap"] == {"title": "Light"}
        assert captured[2][2]["Format"] == "PNG32" and captured[2][2]["Layout_Template"] == "MAP_ONLY"
        assert captured[2][2]["f"] == "json"

        async_res = printing.export_map(
            {"mapOptions": {"extent": {"xmin": 0, "ymin": 0, "xmax": 1, "ymax": 1}}},
            PrintExportOptions(
                format="PDF",
                layout_template="Letter ANSI A Landscape",
                mode="async",
                wait=PrintWaitOptions(poll_interval=0.0, timeout=5.0),
            ),
        )
        assert async_res.url == "/temp/job-abc123.pdf"
        assert async_res.job_id == "job-abc123"
        assert [m.description for m in async_res.messages] == ["Completed", "Layer clipped"]

        standalone_sub = printing.submit_job(_SAMPLE_MAP)
        assert standalone_sub.job_id == "job-abc123" and standalone_sub.job_status == "esriJobSubmitted"
        standalone_res = printing.job_result("job-abc123")
        assert standalone_res.url == "/temp/job-abc123.pdf"

        downloaded = printing.download_result(
            sync_res,
            PrintDownloadOptions(max_bytes=1024, timeout=5.0, extra_headers={"X-Trace": "p1"}),
        )
        assert downloaded.content == b"\x89PNGdata"
        assert downloaded.content_type == "image/png"
        assert downloaded.content_disposition == 'inline; filename="map.png"'

        pdf_file = printing.download_result("https://demo.honua.io/temp/job-abc123.pdf")
        assert pdf_file.content.startswith(b"%PDF-1.7") and pdf_file.content_type == "application/pdf"

        with pytest.raises(HonuaError, match="8-byte limit"):
            printing.download_result("/temp/huge.pdf", PrintDownloadOptions(max_bytes=8))
        with pytest.raises(HonuaHttpError) as http_exc:
            printing.download_result("/temp/missing.pdf")
        assert http_exc.value.status_code == 404
        with pytest.raises(HonuaTransportError):
            printing.download_result("/temp/boom.pdf")
        with pytest.raises(HonuaError):
            printing.download_result("https://evil.example.com/temp/job-abc123.pdf")


def test_sync_printing_failure_states_and_timeout() -> None:
    failed_statuses = [
        {
            "jobId": "job-abc123",
            "jobStatus": "esriJobFailed",
            "messages": [{"type": "esriJobMessageTypeError", "description": "Skia render failed"}],
        }
    ]
    captured: list[tuple[str, str, dict[str, str]]] = []
    with HonuaClient(
        "https://demo.honua.io",
        transport=httpx.MockTransport(_printing_handler(captured, failed_statuses)),
    ) as client:
        printing = PrintingClient(client)
        with pytest.raises(PrintJobFailedError, match="Skia render failed") as exc_info:
            printing.wait_for_job("job-abc123", PrintWaitOptions(poll_interval=0.0, timeout=1.0))
        assert exc_info.value.job_id == "job-abc123" and exc_info.value.status == "esriJobFailed"

        returned = printing.wait_for_job(
            "job-abc123",
            PrintWaitOptions(poll_interval=0.0, timeout=None, on_failure="return"),
        )
        assert returned.is_terminal and returned.failed and not returned.succeeded

    pending_statuses = [{"jobId": "job-abc123", "jobStatus": "esriJobExecuting", "messages": []}]
    with HonuaClient(
        "https://demo.honua.io",
        transport=httpx.MockTransport(_printing_handler(captured, pending_statuses)),
    ) as client:
        printing = PrintingClient(client)
        with pytest.raises(PrintJobTimeoutError, match="did not complete") as timeout_exc:
            printing.wait_for_job("job-abc123", PrintWaitOptions(poll_interval=0.01, timeout=0.0))
        assert timeout_exc.value.job_id == "job-abc123"
        assert timeout_exc.value.last_status.job_status == "esriJobExecuting"


@pytest.mark.anyio
async def test_async_printing_parity_and_errors() -> None:
    captured: list[tuple[str, str, dict[str, str]]] = []
    statuses = [
        {"jobId": "job-abc123", "jobStatus": "esriJobExecuting", "messages": []},
        {
            "jobId": "job-abc123",
            "jobStatus": "esriJobSucceeded",
            "messages": [{"type": "esriJobMessageTypeInformative", "description": "Done"}],
            "results": {"Output_File": {"paramUrl": "results/Output_File"}},
        },
    ]
    handler = _printing_handler(captured, statuses, async_stream=True)
    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        addr = ServiceAddress("https://demo.honua.io/rest/services/Utilities/PrintingTools/GPServer")
        printing = AsyncPrintingClient(client, service_id=addr)
        assert (await printing.task_info()).formats == ("PDF", "PNG32", "JPG")
        assert len(await printing.list_templates()) == 2
        sync_res = await printing.export_map(_SAMPLE_MAP)
        assert sync_res.url == "/temp/sync-output.png"
        sub = await printing.submit_job(_SAMPLE_MAP)
        assert sub.job_id == "job-abc123"
        async_res = await printing.export_map(
            _SAMPLE_MAP,
            PrintExportOptions(mode="async", wait=PrintWaitOptions(poll_interval=0.0, timeout=None)),
        )
        assert async_res.url == "/temp/job-abc123.pdf" and async_res.job_id == "job-abc123"
        assert (await printing.job_result("job-abc123")).url == "/temp/job-abc123.pdf"
        downloaded = await printing.download_result(
            async_res,
            PrintDownloadOptions(max_bytes=1024, timeout=5.0, extra_headers={"X-Trace": "p2"}),
        )
        assert downloaded.content.startswith(b"%PDF-1.7")
        with pytest.raises(HonuaError, match="8-byte limit"):
            await printing.download_result("/temp/huge.pdf", PrintDownloadOptions(max_bytes=8))
        with pytest.raises(HonuaHttpError) as http_exc:
            await printing.download_result("/temp/missing.pdf")
        assert http_exc.value.status_code == 404
        with pytest.raises(HonuaTransportError):
            await printing.download_result("/temp/boom.pdf")
