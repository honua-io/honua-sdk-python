"""Validation, codec error-path, and fallback tests for PrintingClient."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient
from honua_sdk.protocols._printing_codec import (
    parse_execute_response,
    parse_job_result_response,
    parse_job_status_response,
    parse_layout_templates,
    parse_submit_job_response,
    parse_task_info,
)
from honua_sdk.protocols.printing import (
    AsyncPrintingClient,
    ExportMapResult,
    HonuaPrintingError,
    PrintDownloadOptions,
    PrintExportOptions,
    PrintingClient,
    PrintMapExportOptions,
    PrintMapExtent,
    PrintMapOptions,
    PrintMapRequest,
    PrintWaitOptions,
)


class _StubSyncClient:
    def __init__(self, base_url: str, response: httpx.Response) -> None:
        self._base_url = httpx.URL(base_url)
        self._response = response

    def _request_json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        return self._response


class _StubAsyncClient:
    def __init__(self, base_url: str, response: httpx.Response) -> None:
        self._base_url = httpx.URL(base_url)
        self._response = response

    async def _request_json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        return self._response


@pytest.mark.anyio
async def test_printing_download_custom_client_fallback() -> None:
    resp = httpx.Response(
        200,
        content=b"12345",
        headers={"Content-Type": "application/pdf"},
        request=httpx.Request("GET", "https://demo.honua.io/temp/out.pdf"),
    )
    sync_file = PrintingClient(_StubSyncClient("https://demo.honua.io", resp), max_download_bytes=10).download_result(
        ExportMapResult(url="/temp/out.pdf"),
        PrintDownloadOptions(timeout=2.0),
    )
    assert sync_file.content == b"12345"
    async_file = await AsyncPrintingClient(
        _StubAsyncClient("https://demo.honua.io", resp), max_download_bytes=10
    ).download_result("/temp/out.pdf", PrintDownloadOptions(timeout=2.0))
    assert async_file.content == b"12345"


def test_printing_validation_and_codec_error_paths() -> None:
    sample_map = PrintMapRequest(map_options=PrintMapOptions(scale=25000.0))
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda _: httpx.Response(200))) as client:
        with pytest.raises(HonuaPrintingError, match="service_id"):
            PrintingClient(client, service_id="   ")
        with pytest.raises(HonuaPrintingError, match="Invalid service_id"):
            PrintingClient(client, service_id="Utilities/..")
        with pytest.raises(HonuaPrintingError, match="max_bytes"):
            PrintingClient(client, max_download_bytes=0)

        printing = PrintingClient(client)
        with pytest.raises(HonuaPrintingError, match="job_id"):
            printing.job_status("   ")
        with pytest.raises(HonuaPrintingError, match="Path segment"):
            printing.job_status("..")
        with pytest.raises(HonuaPrintingError, match="poll_interval"):
            printing.wait_for_job("j1", PrintWaitOptions(poll_interval=-1.0))
        with pytest.raises(HonuaPrintingError, match="timeout"):
            printing.wait_for_job("j1", PrintWaitOptions(timeout=float("nan")))
        with pytest.raises(HonuaPrintingError, match="on_failure"):
            printing.wait_for_job("j1", PrintWaitOptions(on_failure="ignore"))  # type: ignore[arg-type]
        with pytest.raises(HonuaPrintingError, match="execution mode"):
            printing.export_map(sample_map, PrintExportOptions(mode="batch"))  # type: ignore[arg-type]
        with pytest.raises(HonuaPrintingError, match="Unsupported format"):
            printing.export_map(sample_map, PrintExportOptions(format="SVG"))  # type: ignore[arg-type]
        with pytest.raises(HonuaPrintingError, match="layout_template"):
            printing.export_map(sample_map, PrintExportOptions(layout_template="   "))
        with pytest.raises(HonuaPrintingError, match="empty"):
            printing.export_map({})
        with pytest.raises(HonuaPrintingError, match="PrintMapRequest"):
            printing.export_map("bad")  # type: ignore[arg-type]
        with pytest.raises(HonuaPrintingError, match="finite"):
            printing.export_map(
                PrintMapRequest(map_options=PrintMapOptions(extent=PrintMapExtent(float("nan"), 0, 1, 1)))
            )
        with pytest.raises(HonuaPrintingError, match="dpi"):
            printing.export_map(PrintMapRequest(export_options=PrintMapExportOptions(dpi=0)))
        with pytest.raises(HonuaPrintingError, match="output_size"):
            printing.export_map(PrintMapRequest(export_options=PrintMapExportOptions(output_size=(800, 0))))
        with pytest.raises(HonuaPrintingError, match="result URL"):
            printing.download_result("   ")
        with pytest.raises(HonuaPrintingError, match="max_bytes"):
            printing.download_result("/temp/a.pdf", PrintDownloadOptions(max_bytes=-5))

    assert parse_task_info({"parameters": ["skip-non-mapping"]}).parameters == ()
    assert parse_layout_templates({}) == ()
    assert parse_layout_templates({"results": ["not-a-mapping"]}) == ()
    assert parse_layout_templates({"results": [{"paramName": "Output_JSON", "value": {"not": "a-list"}}]}) == ()
    parsed_json_str = parse_layout_templates({
        "results": [
            {
                "paramName": "Output_JSON",
                "value": json.dumps([
                    {
                        "layoutTemplate": "A4",
                        "pageSize": [8.27, 11.69],
                        "pageUnits": "inches",
                        "webMapFrameSize": [7, 10],
                        "layoutOptions": {"titleText": "skip-non-mapping"},
                    },
                    {
                        "layoutTemplate": "A3",
                        "pageSize": [11.69, 16.54],
                        "pageUnits": "inches",
                        "webMapFrameSize": [10, 14],
                    },
                ]),
            }
        ]
    })
    assert len(parsed_json_str) == 2
    assert parsed_json_str[0].layout_options is not None and parsed_json_str[0].layout_options.title_text is None
    assert parsed_json_str[1].layout_options is None
    assert parse_job_status_response({"jobId": "j1", "jobStatus": "esriJobSubmitted", "messages": "none"}).messages == ()
    with pytest.raises(HonuaPrintingError, match="valid JSON"):
        parse_layout_templates({"results": [{"paramName": "Output_JSON", "value": "{bad"}]})
    with pytest.raises(HonuaPrintingError, match="layoutTemplate"):
        parse_layout_templates({"results": [{"paramName": "Output_JSON", "value": [{}]}]})
    with pytest.raises(HonuaPrintingError, match="2-element"):
        parse_layout_templates({
            "results": [{"paramName": "Output_JSON", "value": [{"layoutTemplate": "A4", "pageSize": [1]}]}]
        })
    with pytest.raises(HonuaPrintingError, match="numeric"):
        parse_layout_templates({
            "results": [{"paramName": "Output_JSON", "value": [{"layoutTemplate": "A4", "pageSize": [True, 2]}]}]
        })
    with pytest.raises(HonuaPrintingError, match="jobId"):
        parse_submit_job_response({"jobStatus": "esriJobSubmitted"})
    with pytest.raises(HonuaPrintingError, match="jobStatus"):
        parse_submit_job_response({"jobId": "j1"})
    with pytest.raises(HonuaPrintingError, match="jobId"):
        parse_job_status_response({"jobStatus": "esriJobSubmitted"})
    with pytest.raises(HonuaPrintingError, match="jobStatus"):
        parse_job_status_response({"jobId": "j1"})
    with pytest.raises(HonuaPrintingError, match="results"):
        parse_execute_response({})
    with pytest.raises(HonuaPrintingError, match="Output_File"):
        parse_execute_response({"results": ["bad"]})
    with pytest.raises(HonuaPrintingError, match="value.url"):
        parse_job_result_response({"paramName": "Output_File", "value": {}})
