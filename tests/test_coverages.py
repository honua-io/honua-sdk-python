"""Tests for OGC API Coverages and WCS 2.0.1 typed clients (sync + async)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    HonuaClient,
    HonuaError,
    HonuaRasterBudgetError,
)
from honua_sdk.protocols.coverages import (
    AsyncCoveragesClient,
    AsyncOgcCoveragesClient,
    AsyncWcsClient,
    CoverageAxisSubset,
    CoverageRequest,
    CoverageScaleSize,
    CoveragesClient,
    HonuaWcsExceptionError,
    OgcCoveragesClient,
    WcsCapabilitiesRequest,
    WcsClient,
    WcsGetCoverageRequest,
)

FIXTURES = Path(__file__).parent / "fixtures" / "raster"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _load_raster_fixtures() -> dict[str, Any]:
    return {
        "collection": json.loads((FIXTURES / "coverages_collection.json").read_text(encoding="utf-8")),
        "schema": json.loads((FIXTURES / "coverages_schema.json").read_text(encoding="utf-8")),
        "geotiff": (FIXTURES / "none_uint8.tif").read_bytes(),
        "wcs_caps": (FIXTURES / "wcs_capabilities.xml").read_text(encoding="utf-8"),
        "wcs_desc": (FIXTURES / "wcs_describe_coverage.xml").read_text(encoding="utf-8"),
    }


def _coverages_transport(fixtures: dict[str, Any], seen: list[dict[str, Any]]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        raw_path = request.url.raw_path.decode("ascii").split("?")[0]
        seen.append(
            {
                "path": raw_path,
                "params": list(request.url.params.multi_items()),
                "accept": request.headers.get("accept"),
            }
        )
        if raw_path == "/ogc/coverages":
            return httpx.Response(200, json={"title": "Honua OGC API Coverages", "links": []})
        if raw_path == "/ogc/coverages/conformance":
            return httpx.Response(200, json={"conformsTo": ["http://www.opengis.net/spec/ogcapi-coverages-1/1.0/conf/core"]})
        if raw_path == "/ogc/coverages/collections":
            return httpx.Response(200, json={"collections": [fixtures["collection"]], "links": []})
        if raw_path == "/ogc/coverages/collections/1":
            return httpx.Response(200, json=fixtures["collection"])
        if raw_path == "/ogc/coverages/collections/1/schema":
            return httpx.Response(200, json=fixtures["schema"])
        if raw_path == "/ogc/coverages/collections/1/coverage":
            return httpx.Response(
                200,
                content=fixtures["geotiff"],
                headers={"Content-Type": "image/tiff; application=geotiff", "Content-Disposition": 'inline; filename="1.tif"'},
            )
        if raw_path.endswith("/wcs") or raw_path.endswith("/WCS") or "/ogc/wcs/" in raw_path:
            req_op = request.url.params.get("REQUEST")
            if req_op == "GetCapabilities":
                return httpx.Response(200, text=fixtures["wcs_caps"], headers={"Content-Type": "application/xml"})
            if req_op == "DescribeCoverage":
                return httpx.Response(200, text=fixtures["wcs_desc"], headers={"Content-Type": "application/xml"})
            if req_op == "GetCoverage":
                return httpx.Response(200, content=fixtures["geotiff"], headers={"Content-Type": "image/tiff"})
        return httpx.Response(404, json={"detail": "not found"})

    return httpx.MockTransport(handler)


def test_coverages_client_discovery_metadata_and_typed_geotiff_download() -> None:
    fixtures = _load_raster_fixtures()
    seen: list[dict[str, Any]] = []
    assert CoveragesClient is OgcCoveragesClient
    assert AsyncCoveragesClient is AsyncOgcCoveragesClient

    with HonuaClient("https://honua.example", transport=_coverages_transport(fixtures, seen)) as client:
        cov = client.ogc_coverages()
        assert cov.landing()["title"] == "Honua OGC API Coverages"
        assert cov.conformance()["conformsTo"]
        assert len(cov.collections()["collections"]) == 1

        domain = cov.domain_set("1")
        assert domain.collection_id == "1"
        assert domain.crs == "http://www.opengis.net/def/crs/EPSG/0/3857"
        assert domain.bbox == (-156.7, 20.5, -155.9, 21.1)
        assert [axis.name for axis in domain.axes] == ["x", "y"]
        assert domain.axes[0].resolution == 695.75

        range_type = cov.range_type("1")
        assert range_type.collection_id == "1"
        assert [f.name for f in range_type.fields] == ["elevation", "quality"]
        assert range_type.fields[0].no_data == (-9999,)
        assert range_type.fields[1].no_data == (0,)

        result = cov.get_coverage(
            "1",
            CoverageRequest(
                bbox=(-156.7, 20.5, -155.9, 21.1),
                bbox_crs="http://www.opengis.net/def/crs/OGC/1.3/CRS84",
                output_crs="http://www.opengis.net/def/crs/EPSG/0/3857",
                subsets=(
                    CoverageAxisSubset("x", -156.6, -156.0),
                    CoverageAxisSubset("time", "2026-01-01T00:00:00Z"),
                ),
                datetime="2026-01-01/2026-01-31",
                properties=("elevation",),
                scale_size=CoverageScaleSize(width=64, height=64),
                response_format="image/tiff",
            ),
        )
        assert result.content == fixtures["geotiff"]
        assert result.content[:2] == b"II"
        assert result.content_type == "image/tiff"
        assert result.content_disposition == 'inline; filename="1.tif"'

    last = seen[-1]
    assert last["path"] == "/ogc/coverages/collections/1/coverage"
    assert last["accept"] == "image/tiff"
    params = last["params"]
    assert ("f", "geotiff") in params
    assert ("bbox", "-156.7,20.5,-155.9,21.1") in params
    assert ("scale-size", "x(64),y(64)") in params
    assert ("properties", "elevation") in params
    assert ("subset", "x(-156.6,-156.0)") in params
    assert ("subset", 'time("2026-01-01T00:00:00Z")') in params


def test_coverages_client_validation_and_413_budget_error() -> None:
    fixtures = _load_raster_fixtures()
    with HonuaClient("https://honua.example", transport=_coverages_transport(fixtures, [])) as client:
        cov = client.ogc_coverages()
        with pytest.raises(ValueError, match="allow_full_coverage"):
            cov.get_coverage("1", CoverageRequest())
        with pytest.raises(ValueError, match="only one coverage scaling method"):
            cov.get_coverage("1", CoverageRequest(scale_factor=0.5, resolution=30.0))
        with pytest.raises(ValueError, match="Unsupported OGC coverage format"):
            cov.get_coverage("1", CoverageRequest(allow_full_coverage=True, response_format="image/bmp"))
        with pytest.raises(HonuaError, match="exceeds max_response_bytes"):
            cov.get_coverage("1", CoverageRequest(allow_full_coverage=True, max_response_bytes=16))

    budget_transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            413,
            headers={"Content-Type": "application/problem+json"},
            json={
                "type": "https://honua.io/problems/raster-budget-exceeded",
                "title": "Payload Too Large",
                "status": 413,
                "detail": "Requested 100000000 cells exceeds maxOutputCells limit 16777216.",
                "code": "RASTER_BUDGET_EXCEEDED",
                "surface": "ogc-coverages",
                "operation": "get-coverage",
                "dimension": "maxOutputCells",
                "requested": 100_000_000,
                "limit": 16_777_216,
                "promotion": {
                    "processId": "raster.resample",
                    "submitUrl": "/ogc/processes/processes/raster.resample/execution",
                    "guidance": "Submit via OGC API Processes.",
                },
            },
        )
    )
    with HonuaClient("https://honua.example", transport=budget_transport) as client:
        with pytest.raises(HonuaRasterBudgetError) as exc:
            client.ogc_coverages().get_coverage("1", CoverageRequest(bbox=(0, 0, 10, 10)))
        assert exc.value.status_code == 413
        assert exc.value.dimension == "maxOutputCells"
        assert exc.value.requested == 100_000_000
        assert exc.value.limit == 16_777_216
        assert exc.value.promotion is not None
        assert exc.value.promotion.process_id == "raster.resample"


def test_wcs_client_capabilities_describe_and_get_coverage() -> None:
    fixtures = _load_raster_fixtures()
    seen: list[dict[str, Any]] = []

    with HonuaClient("https://honua.example", transport=_coverages_transport(fixtures, seen)) as client:
        wcs = client.wcs("imagery")
        assert isinstance(wcs, WcsClient)
        caps = wcs.capabilities(WcsCapabilitiesRequest(sections=("ServiceIdentification", "Contents")))
        assert caps.version == "2.0.1"
        assert caps.title == "Honua WCS 2.0.1 Imagery Service"
        assert caps.operations == ("GetCapabilities", "DescribeCoverage", "GetCoverage")
        assert caps.coverage_ids == ("maui_dem",)
        assert "image/tiff" in caps.formats

        descriptions = wcs.describe_coverage("maui_dem")
        assert len(descriptions) == 1
        desc = descriptions[0]
        assert desc.coverage_id == "maui_dem"
        assert desc.crs == "http://www.opengis.net/def/crs/EPSG/0/3857"
        assert desc.axis_labels == ("x", "y")
        assert desc.lower_corner == (-17443764, 2332541)
        assert desc.upper_corner == (-17354708, 2404136)
        assert desc.fields[0].name == "elevation"
        assert desc.fields[0].no_data == (-9999,)

        result = wcs.get_coverage(
            "maui_dem",
            WcsGetCoverageRequest(
                subsets=(CoverageAxisSubset("x", -17440000, -17400000), CoverageAxisSubset("y", 2340000, 2380000)),
                subsetting_crs="http://www.opengis.net/def/crs/EPSG/0/3857",
                output_crs="http://www.opengis.net/def/crs/EPSG/0/3857",
                range_subset=("elevation",),
                scale_size={"x": 128, "y": 128},
                interpolation="bilinear",
                response_format="image/tiff",
            ),
        )
        assert result.content == fixtures["geotiff"]
        assert result.content_type == "image/tiff"

        alt = client.wcs("imagery", base_path="/rest/services/7/ImageServer/WCS")
        alt_res = alt.get_coverage(
            "maui_dem",
            WcsGetCoverageRequest(bbox=(-156.7, 20.5, -155.9, 21.1), bbox_crs="EPSG:4326", scale_axes={"x": 2.0}),
        )
        assert alt_res.content == fixtures["geotiff"]

    get_cov_call = seen[2]
    assert get_cov_call["path"] == "/ogc/services/imagery/wcs"
    assert ("SUBSET", "x(-17440000,-17400000)") in get_cov_call["params"]
    assert ("SUBSET", "y(2340000,2380000)") in get_cov_call["params"]
    assert ("SCALESIZE", "x(128),y(128)") in get_cov_call["params"]
    assert ("RANGESUBSET", "elevation") in get_cov_call["params"]
    assert seen[3]["path"] == "/rest/services/7/ImageServer/WCS"


def test_wcs_client_validation_and_ows_exceptions() -> None:
    ows_400 = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<ows:ExceptionReport xmlns:ows="http://www.opengis.net/ows/2.0" version="2.0.0">'
        '<ows:Exception exceptionCode="InvalidSubsetting" locator="SUBSET">'
        "<ows:ExceptionText>Subset outside coverage bounds.</ows:ExceptionText>"
        "</ows:Exception></ows:ExceptionReport>"
    )
    ows_413 = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<ows:ExceptionReport xmlns:ows="http://www.opengis.net/ows/2.0" version="2.0.0">'
        '<ows:Exception exceptionCode="NoApplicableCode" locator="maxOutputCells">'
        "<ows:ExceptionText>Raster request exceeded synchronous budget.</ows:ExceptionText>"
        "</ows:Exception></ows:ExceptionReport>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("COVERAGEID") == "huge":
            return httpx.Response(413, text=ows_413, headers={"Content-Type": "application/xml"})
        if request.url.params.get("COVERAGEID") == "xml200":
            return httpx.Response(200, text=ows_400, headers={"Content-Type": "application/xml"})
        return httpx.Response(400, text=ows_400, headers={"Content-Type": "application/xml"})

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        wcs = client.wcs("imagery")
        with pytest.raises(ValueError, match="mutually exclusive"):
            wcs.get_coverage(
                "maui_dem",
                WcsGetCoverageRequest(bbox=(0, 0, 1, 1), subsets=(CoverageAxisSubset("x", 0, 1),)),
            )
        with pytest.raises(ValueError, match="BBOXCRS and SUBSETTINGCRS"):
            wcs.get_coverage(
                "maui_dem",
                WcsGetCoverageRequest(bbox=(0, 0, 1, 1), bbox_crs="EPSG:4326", subsetting_crs="EPSG:3857"),
            )
        with pytest.raises(ValueError, match="only one WCS scaling method"):
            wcs.get_coverage("maui_dem", WcsGetCoverageRequest(scale_factor=2.0, scale_axes={"x": 2.0}))
        with pytest.raises(ValueError, match="relative same-origin"):
            client.wcs("imagery", base_path="https://evil.example/wcs")

        with pytest.raises(HonuaWcsExceptionError) as ows_err:
            wcs.get_coverage("bad", WcsGetCoverageRequest(allow_full_coverage=True))
        assert ows_err.value.status_code == 400
        assert ows_err.value.exception_code == "InvalidSubsetting"
        assert ows_err.value.locator == "SUBSET"

        with pytest.raises(HonuaWcsExceptionError) as xml200_err:
            wcs.get_coverage("xml200", WcsGetCoverageRequest(allow_full_coverage=True))
        assert xml200_err.value.exception_code == "InvalidSubsetting"

        with pytest.raises(HonuaRasterBudgetError) as budget_err:
            wcs.get_coverage("huge", WcsGetCoverageRequest(allow_full_coverage=True))
        assert budget_err.value.status_code == 413
        assert budget_err.value.dimension == "maxOutputCells"
        assert budget_err.value.surface == "wcs"


@pytest.mark.anyio
async def test_async_coverages_and_wcs_parity() -> None:
    fixtures = _load_raster_fixtures()
    seen: list[dict[str, Any]] = []
    async with AsyncHonuaClient("https://honua.example", transport=_coverages_transport(fixtures, seen)) as client:
        cov = client.ogc_coverages()
        assert (await cov.domain_set("1")).collection_id == "1"
        assert (await cov.range_type("1")).fields[0].name == "elevation"
        ogc_res = await cov.get_coverage("1", CoverageRequest(scale_factor=0.5, response_format="image/tiff"))
        assert ogc_res.content == fixtures["geotiff"]

        wcs = client.wcs("imagery")
        assert isinstance(wcs, AsyncWcsClient)
        caps = await wcs.capabilities()
        assert caps.coverage_ids == ("maui_dem",)
        descs = await wcs.describe_coverage(["maui_dem"])
        assert descs[0].coverage_id == "maui_dem"
        wcs_res = await wcs.get_coverage("maui_dem", WcsGetCoverageRequest(scale_extent=(CoverageAxisSubset("x", 0, 64),)))
        assert wcs_res.content == fixtures["geotiff"]


class _CountingSyncStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes], emitted: list[int]) -> None:
        self._chunks = chunks
        self._emitted = emitted

    def __iter__(self) -> Any:
        for chunk in self._chunks:
            self._emitted.append(len(chunk))
            yield chunk


class _CountingAsyncStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], emitted: list[int]) -> None:
        self._chunks = chunks
        self._emitted = emitted

    async def __aiter__(self) -> Any:
        for chunk in self._chunks:
            self._emitted.append(len(chunk))
            yield chunk


def test_coverage_streaming_enforces_max_response_bytes_sync() -> None:
    emitted: list[int] = []
    chunks = [b"a" * 32, b"b" * 32, b"c" * 32, b"d" * 32]

    def handler(req: httpx.Request) -> httpx.Response:
        if "declared" in str(req.url):
            headers = {"Content-Type": "image/tiff", "Content-Length": "9999"}
            return httpx.Response(200, headers=headers, stream=_CountingSyncStream(chunks, emitted))
        return httpx.Response(200, headers={"Content-Type": "image/tiff"}, stream=_CountingSyncStream(chunks, emitted))

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(HonuaError, match="9999 bytes.*max_response_bytes"):
            client.ogc_coverages().get_coverage("declared", CoverageRequest(allow_full_coverage=True, max_response_bytes=64))
        assert emitted == []

        with pytest.raises(HonuaError, match="max_response_bytes"):
            client.wcs("imagery").get_coverage("chunked", WcsGetCoverageRequest(allow_full_coverage=True, max_response_bytes=50))
        assert len(emitted) == 2


@pytest.mark.anyio
async def test_coverage_streaming_enforces_max_response_bytes_async() -> None:
    emitted: list[int] = []
    chunks = [b"a" * 32, b"b" * 32, b"c" * 32, b"d" * 32]

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "image/tiff"}, stream=_CountingAsyncStream(chunks, emitted))

    async with AsyncHonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(HonuaError, match="max_response_bytes"):
            await client.ogc_coverages().get_coverage("1", CoverageRequest(allow_full_coverage=True, max_response_bytes=50))
        assert len(emitted) == 2
