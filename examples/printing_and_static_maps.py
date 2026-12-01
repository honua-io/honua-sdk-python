"""Runnable offline walkthrough of ``PrintingClient`` and ``StaticMapClient``.

Uses ``httpx.MockTransport`` to demonstrate synchronous and asynchronous print
layout exports, bounded artifact downloads, and static map URL generation plus
bounded image fetching without requiring a live server.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from honua_sdk import HonuaClient
from honua_sdk.protocols.printing import (
    PrintDownloadOptions,
    PrintExportOptions,
    PrintMapExportOptions,
    PrintMapExtent,
    PrintMapLayoutOptions,
    PrintMapOptions,
    PrintMapRequest,
    PrintOperationalLayer,
    PrintSpatialReference,
    PrintWaitOptions,
)
from honua_sdk.protocols.static_map import (
    StaticMapBbox,
    StaticMapCenter,
    StaticMapFetchOptions,
    StaticMapMarker,
    StaticMapPath,
    StaticMapRequest,
)

_PRINT_PREFIX = "/rest/services/Utilities/PrintingTools/GPServer"
_EXPORT_PATH = f"{_PRINT_PREFIX}/Export%20Web%20Map%20Task"
_TEMPLATES_PATH = f"{_PRINT_PREFIX}/Get%20Layout%20Templates%20Info%20Task"

_TASK_INFO: dict[str, Any] = {
    "name": "Export Web Map Task",
    "displayName": "Export Map",
    "parameters": [
        {"name": "Format", "dataType": "GPString", "choiceList": ["PDF", "PNG32", "JPG"]},
        {"name": "Layout_Template", "dataType": "GPString", "choiceList": ["MAP_ONLY", "Letter ANSI A Landscape"]},
    ],
}

_TEMPLATES: dict[str, Any] = {
    "results": [
        {
            "paramName": "Output_JSON",
            "dataType": "GPString",
            "value": [
                {"layoutTemplate": "MAP_ONLY", "pageSize": [8.5, 11.0], "pageUnits": "inches", "webMapFrameSize": [8.5, 11.0]},
                {"layoutTemplate": "Letter ANSI A Landscape", "pageSize": [11.0, 8.5], "pageUnits": "inches", "webMapFrameSize": [10.0, 6.5]},
            ],
        }
    ],
    "messages": [],
}

_SAMPLE_PRINT_REQUEST = PrintMapRequest(
    map_options=PrintMapOptions(
        extent=PrintMapExtent(
            xmin=-157.95,
            ymin=21.25,
            xmax=-157.75,
            ymax=21.40,
            spatial_reference=PrintSpatialReference(wkid=4326),
        ),
        scale=50000.0,
    ),
    operational_layers=(
        PrintOperationalLayer(
            id="parcels",
            title="Parcels",
            url="https://demo.honua.example/rest/services/parcels/FeatureServer/0",
            opacity=0.9,
            visibility=True,
        ),
    ),
    export_options=PrintMapExportOptions(dpi=150, output_size=(1200, 800)),
    layout_options=PrintMapLayoutOptions(title_text="Honolulu Overview", show_legend=True),
)


@dataclass(frozen=True)
class PrintingAndStaticMapsSummary:
    """Structured receipt produced by :func:`run_example`."""

    advertised_formats: tuple[str, ...]
    template_count: int
    sync_pdf_bytes: int
    async_job_id: str | None
    static_center_url: str
    static_bbox_url: str
    static_image_bytes: int


def build_mock_transport() -> httpx.MockTransport:
    """Build an ``httpx.MockTransport`` serving PrintingTools and StaticMap endpoints."""
    poll_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        raw_path = request.url.raw_path.decode("ascii").split("?", 1)[0]
        if raw_path == _EXPORT_PATH:
            return httpx.Response(200, json=_TASK_INFO)
        if raw_path == f"{_TEMPLATES_PATH}/execute":
            return httpx.Response(200, json=_TEMPLATES)
        if raw_path == f"{_EXPORT_PATH}/execute":
            return httpx.Response(
                200,
                json={"results": [{"paramName": "Output_File", "dataType": "GPDataFile", "value": {"url": "https://demo.honua.example/output/map.pdf"}}]},
            )
        if raw_path == f"{_EXPORT_PATH}/submitJob":
            return httpx.Response(200, json={"jobId": "print-job-42", "jobStatus": "esriJobSubmitted"})
        if raw_path == f"{_EXPORT_PATH}/jobs/print-job-42":
            poll_count += 1
            status = "esriJobExecuting" if poll_count == 1 else "esriJobSucceeded"
            return httpx.Response(200, json={"jobId": "print-job-42", "jobStatus": status})
        if raw_path == f"{_EXPORT_PATH}/jobs/print-job-42/results/Output_File":
            return httpx.Response(
                200,
                json={"paramName": "Output_File", "dataType": "GPDataFile", "value": {"url": "https://demo.honua.example/output/map.png"}},
            )
        if raw_path == "/output/map.pdf":
            return httpx.Response(200, content=b"%PDF-1.7\nHonuaPrintOutput", headers={"content-type": "application/pdf"})
        if raw_path.startswith("/static/maui-zoning/"):
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nstaticmap", headers={"content-type": "image/png", "etag": '"v1"'})
        return httpx.Response(404, json={"error": {"code": 404, "message": f"No mock route for {raw_path}"}})

    return httpx.MockTransport(handler)


def _run_printing(client: HonuaClient) -> tuple[tuple[str, ...], int, int, str | None]:
    printer = client.printing()
    info = printer.task_info()
    templates = printer.list_templates()
    sync_export = printer.export_map(
        _SAMPLE_PRINT_REQUEST,
        PrintExportOptions(format="PDF", layout_template="Letter ANSI A Landscape", mode="sync"),
    )
    pdf = printer.download_result(sync_export, PrintDownloadOptions(max_bytes=1024 * 1024))
    async_export = printer.export_map(
        _SAMPLE_PRINT_REQUEST,
        PrintExportOptions(format="PNG32", mode="async", wait=PrintWaitOptions(poll_interval=0.0, timeout=5.0)),
    )
    return info.formats, len(templates), len(pdf.content), async_export.job_id


def _run_static_maps(client: HonuaClient) -> tuple[str, str, int]:
    static_map = client.static_map()
    center_req = StaticMapRequest(
        service_id="maui-zoning",
        center=StaticMapCenter(lon=-156.47, lat=20.89, zoom=12),
        width=800,
        height=600,
        format="png",
        dpi=150,
        layers=(2,),
        markers=(StaticMapMarker(lon=-156.47, lat=20.89, color="#0D9488"),),
        path=StaticMapPath(vertices=((-156.50, 20.88), (-156.44, 20.90)), color="#2563EB", stroke_width=2.0),
    )
    center_url = static_map.url(center_req)
    image = static_map.fetch(center_req, StaticMapFetchOptions(max_bytes=1024 * 1024))
    bbox_url = static_map.url(
        StaticMapRequest(
            service_id="maui-zoning",
            bbox=StaticMapBbox(xmin=-156.69, ymin=20.57, xmax=-155.97, ymax=21.03),
            width=640,
            height=480,
            format="webp",
        )
    )
    return center_url, bbox_url, len(image.content)


def run_example(transport: httpx.BaseTransport | None = None) -> PrintingAndStaticMapsSummary:
    """Run PrintingClient (sync + async) and StaticMapClient workflows."""
    active_transport = transport or build_mock_transport()
    with HonuaClient("https://demo.honua.example", transport=active_transport) as client:
        formats, template_count, pdf_bytes, job_id = _run_printing(client)
        center_url, bbox_url, image_bytes = _run_static_maps(client)

    return PrintingAndStaticMapsSummary(
        advertised_formats=formats,
        template_count=template_count,
        sync_pdf_bytes=pdf_bytes,
        async_job_id=job_id,
        static_center_url=center_url,
        static_bbox_url=bbox_url,
        static_image_bytes=image_bytes,
    )


def format_summary(summary: PrintingAndStaticMapsSummary) -> str:
    """Format a :class:`PrintingAndStaticMapsSummary` for terminal output."""
    return "\n".join(
        [
            f"Printing formats: {', '.join(summary.advertised_formats)} ({summary.template_count} templates)",
            f"Sync PDF downloaded: {summary.sync_pdf_bytes} B; async job: {summary.async_job_id}",
            f"Static map center URL: {summary.static_center_url}",
            f"Static map bbox URL: {summary.static_bbox_url}",
            f"Static map image fetched: {summary.static_image_bytes} B",
        ]
    )


def main() -> int:
    """Run the offline printing and static maps example."""
    print(format_summary(run_example()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
