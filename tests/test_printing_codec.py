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


def test_printing_client_validation_errors() -> None:
    sample_map = PrintMapRequest(map_options=PrintMapOptions(scale=25000.0))
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda _: httpx.Response(200))) as client:
        for kwargs, match in (({"service_id": "   "}, "service_id"), ({"service_id": "Utilities/.."}, "Invalid service_id"), ({"max_download_bytes": 0}, "max_bytes")):
            with pytest.raises(HonuaPrintingError, match=match):
                PrintingClient(client, **kwargs)  # type: ignore[arg-type]

        printing = PrintingClient(client)
        for bad_job, match in (("   ", "job_id"), ("..", "Path segment")):
            with pytest.raises(HonuaPrintingError, match=match):
                printing.job_status(bad_job)
        for wait_opts, match in (
            (PrintWaitOptions(poll_interval=-1.0), "poll_interval"),
            (PrintWaitOptions(timeout=float("nan")), "timeout"),
            (PrintWaitOptions(on_failure="ignore"), "on_failure"),  # type: ignore[arg-type]
        ):
            with pytest.raises(HonuaPrintingError, match=match):
                printing.wait_for_job("j1", wait_opts)
        for req, opts, match in (
            (sample_map, PrintExportOptions(mode="batch"), "execution mode"),  # type: ignore[arg-type]
            (sample_map, PrintExportOptions(format="SVG"), "Unsupported format"),  # type: ignore[arg-type]
            (sample_map, PrintExportOptions(layout_template="   "), "layout_template"),
            ({}, None, "empty"),
            ("bad", None, "PrintMapRequest"),  # type: ignore[arg-type]
            (PrintMapRequest(map_options=PrintMapOptions(extent=PrintMapExtent(float("nan"), 0, 1, 1))), None, "finite"),
            (PrintMapRequest(export_options=PrintMapExportOptions(dpi=0)), None, "dpi"),
            (PrintMapRequest(export_options=PrintMapExportOptions(output_size=(800, 0))), None, "output_size"),
        ):
            with pytest.raises(HonuaPrintingError, match=match):
                printing.export_map(req, opts)  # type: ignore[arg-type]
        with pytest.raises(HonuaPrintingError, match="result URL"):
            printing.download_result("   ")
        with pytest.raises(HonuaPrintingError, match="max_bytes"):
            printing.download_result("/temp/a.pdf", PrintDownloadOptions(max_bytes=-5))


def test_printing_codec_parse_errors() -> None:
    assert parse_task_info({"parameters": ["skip-non-mapping"]}).parameters == ()
    assert parse_layout_templates({}) == ()
    assert parse_layout_templates({"results": ["not-a-mapping"]}) == ()
    assert parse_layout_templates({"results": [{"paramName": "Output_JSON", "value": {"not": "a-list"}}]}) == ()
    parsed = parse_layout_templates({
        "results": [{
            "paramName": "Output_JSON",
            "value": json.dumps([
                {"layoutTemplate": "A4", "pageSize": [8.27, 11.69], "pageUnits": "inches", "webMapFrameSize": [7, 10], "layoutOptions": {"titleText": "skip"}},
                {"layoutTemplate": "A3", "pageSize": [11.69, 16.54], "pageUnits": "inches", "webMapFrameSize": [10, 14]},
            ]),
        }]
    })
    assert len(parsed) == 2 and parsed[0].layout_options is not None and parsed[0].layout_options.title_text is None
    assert parsed[1].layout_options is None
    assert parse_job_status_response({"jobId": "j1", "jobStatus": "esriJobSubmitted", "messages": "none"}).messages == ()
    for fn, payload, match in (
        (parse_layout_templates, {"results": [{"paramName": "Output_JSON", "value": "{bad"}]}, "valid JSON"),
        (parse_layout_templates, {"results": [{"paramName": "Output_JSON", "value": [{}]}]}, "layoutTemplate"),
        (parse_layout_templates, {"results": [{"paramName": "Output_JSON", "value": [{"layoutTemplate": "A4", "pageSize": [1]}]}]}, "2-element"),
        (parse_layout_templates, {"results": [{"paramName": "Output_JSON", "value": [{"layoutTemplate": "A4", "pageSize": [True, 2]}]}]}, "numeric"),
        (parse_submit_job_response, {"jobStatus": "esriJobSubmitted"}, "jobId"),
        (parse_submit_job_response, {"jobId": "j1"}, "jobStatus"),
        (parse_job_status_response, {"jobStatus": "esriJobSubmitted"}, "jobId"),
        (parse_job_status_response, {"jobId": "j1"}, "jobStatus"),
        (parse_execute_response, {}, "results"),
        (parse_execute_response, {"results": ["bad"]}, "Output_File"),
        (parse_job_result_response, {"paramName": "Output_File", "value": {}}, "value.url"),
    ):
        with pytest.raises(HonuaPrintingError, match=match):
            fn(payload)
