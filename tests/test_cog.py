"""Tests for bounded COG sessions (direct HTTP Range reads + managed R4 tile route)."""

from __future__ import annotations

import builtins
import struct
import zlib
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import (
    AsyncCogSession,
    AsyncHonuaClient,
    CogSession,
    HonuaClient,
    HonuaRasterBudgetError,
)
from honua_sdk.cog import (
    CogMetadata,
    CogOverviewLevel,
    CogSessionOptions,
    CogSupportDisposition,
    CogTileRequest,
    CogTransferLimits,
    HonuaCogError,
    HonuaCogUnsupportedError,
    evaluate_cog_support,
    evaluate_cog_tile_matrix_set,
)
from honua_sdk._cog_tiff import parse_tiff_header
from honua_sdk._cog_window import decode_tile_bytes

FIXTURES = Path(__file__).parent / "fixtures" / "raster"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _range_transport(
    payload: bytes,
    log: list[dict[str, Any]],
    *,
    etag_after: tuple[int, str] | None = None,
) -> httpx.MockTransport:
    default_etag = '"cog-etag-v1"'

    def handler(request: httpx.Request) -> httpx.Response:
        range_header = request.headers.get("range")
        log.append({"method": request.method, "url": str(request.url), "range": range_header})
        if not range_header or not range_header.startswith("bytes="):
            return httpx.Response(200, content=payload, headers={"etag": default_etag})
        start_s, end_s = range_header.removeprefix("bytes=").split("-", 1)
        start, end = int(start_s), min(int(end_s), len(payload) - 1)
        active_etag = etag_after[1] if etag_after and len(log) >= etag_after[0] else default_etag
        return httpx.Response(
            206,
            content=payload[start : end + 1],
            headers={"Content-Range": f"bytes {start}-{end}/{len(payload)}", "ETag": active_etag},
        )

    return httpx.MockTransport(handler)


def test_cog_session_reads_deflate_fixture_via_range_only_without_full_download() -> None:
    fixture_bytes = (FIXTURES / "cog_roster_z12_deflate.tif").read_bytes()
    log: list[dict[str, Any]] = []
    opts = CogSessionOptions(
        transport=_range_transport(fixture_bytes, log),
        limits=CogTransferLimits(initial_header_bytes=1200),
    )

    with CogSession.open("https://cdn.example/cog_roster_z12_deflate.tif", options=opts) as session:
        meta = session.inspect()
        assert (meta.width, meta.height, meta.tile_width, meta.tile_height) == (512, 512, 256, 256)
        assert (meta.compression, meta.pixel_type, meta.srid, len(meta.overviews)) == ("DEFLATE", "uint8", 3857, 2)
        assert meta.bounds is not None

        support = session.check_support("png")
        assert support.is_supported is True
        assert support.disposition == CogSupportDisposition.DIRECT_SERVE

        minx, miny, maxx, maxy = meta.bounds
        quarter_bbox = (minx, (miny + maxy) / 2.0, (minx + maxx) / 2.0, maxy)
        window = session.read_window(quarter_bbox, (32, 32))
        assert (window.width, window.height, window.band_count, window.crs) == (32, 32, 1, "EPSG:3857")
        assert len(window.raw_samples) == 32 * 32
        assert all(entry["range"] is not None for entry in log)
        ledger = session.transfer()
        assert ledger.requests == len(log)
        assert ledger.bytes_fetched < len(fixture_bytes)


def test_cog_session_reads_uncompressed_fixture_and_numpy_adapter() -> None:
    fixture_bytes = (FIXTURES / "none_uint8.tif").read_bytes()
    log: list[dict[str, Any]] = []
    opts = CogSessionOptions(
        transport=_range_transport(fixture_bytes, log),
        limits=CogTransferLimits(initial_header_bytes=512),
    )

    with CogSession.open("https://cdn.example/none_uint8.tif", options=opts) as session:
        meta = session.inspect()
        assert meta.compression == "NONE"
        assert meta.bounds is not None
        window = session.read_window(meta.bounds, (16, 16))
        assert len(window.raw_samples) == 256
        assert all(entry["range"] is not None for entry in log)
        try:
            import numpy as np  # type: ignore[import-not-found]
        except ImportError:
            with pytest.raises(ImportError, match="numpy is required"):
                window.to_numpy()
        else:
            arr = window.to_numpy()
            assert isinstance(arr, np.ndarray)
            assert arr.shape == (1, 16, 16)
            assert arr.dtype == np.uint8
            assert np.asarray(window).shape == (1, 16, 16)


def test_cog_window_missing_rioxarray_raises_clear_import_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fixture_bytes = (FIXTURES / "cog_roster_z12_deflate.tif").read_bytes()
    opts = CogSessionOptions(
        transport=_range_transport(fixture_bytes, []),
        limits=CogTransferLimits(initial_header_bytes=1200),
    )
    with CogSession.open("https://cdn.example/cog.tif", options=opts) as session:
        meta = session.inspect()
        assert meta.bounds is not None
        window = session.read_window(meta.bounds, (4, 4))

    real_import = builtins.__import__

    def blocked_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name in {"rioxarray", "xarray", "rasterio", "rasterio.transform"}:
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked_import)
    with pytest.raises(ImportError, match="honua-sdk\\[raster\\]"):
        window.to_rioxarray()


@pytest.mark.anyio
async def test_async_cog_session_reads_stac_asset_via_range_requests() -> None:
    fixture_bytes = (FIXTURES / "cog_roster_z12_deflate.tif").read_bytes()
    log: list[dict[str, Any]] = []
    opts = CogSessionOptions(
        transport=_range_transport(fixture_bytes, log),
        limits=CogTransferLimits(initial_header_bytes=512),
    )
    asset = {
        "href": "https://cdn.example/items/dem.tif",
        "type": "image/tiff; application=geotiff; profile=cloud-optimized",
    }
    async with AsyncCogSession.from_stac_asset(asset, options=opts) as session:
        meta = await session.inspect()
        assert meta.bounds is not None
        window = await session.read_window(meta.bounds, (8, 8))
        assert len(window.raw_samples) == 64
        assert session.transfer().metadata_requests >= 2
        assert all(entry["range"] is not None for entry in log)


def test_cog_session_fail_closed_range_and_validation_guards() -> None:
    fixture_bytes = (FIXTURES / "cog_roster_z12_deflate.tif").read_bytes()

    with pytest.raises(HonuaCogError) as url_err:
        CogSession.open("file:///tmp/local.tif")
    assert url_err.value.code == "unsafe-asset-url"

    with pytest.raises(HonuaCogError) as stac_err:
        CogSession.from_stac_asset({"href": "https://cdn.example/doc.json", "type": "application/json"})
    assert stac_err.value.code == "invalid-candidate"

    for resp, expected_code in (
        (httpx.Response(200, content=fixture_bytes), "whole-file-disallowed"),
        (httpx.Response(302, headers={"Location": "https://other.example/x"}), "redirect-disallowed"),
        (httpx.Response(206, content=b"1234", headers={"Content-Range": "invalid"}), "invalid-range-response"),
    ):
        with CogSession.open(
            "https://cdn.example/cog.tif",
            options=CogSessionOptions(transport=httpx.MockTransport(lambda _r, r=resp: r)),
        ) as sess:
            with pytest.raises(HonuaCogError) as exc:
                sess.inspect()
            assert exc.value.code == expected_code

    drift_transport = _range_transport(fixture_bytes, [], etag_after=(2, '"v2"'))
    with CogSession.open(
        "https://cdn.example/cog.tif",
        options=CogSessionOptions(transport=drift_transport, limits=CogTransferLimits(initial_header_bytes=512)),
    ) as sess:
        with pytest.raises(HonuaCogError) as exc:
            sess.inspect()
        assert exc.value.code == "asset-changed"


def test_cog_support_matrix_cells_and_horizontal_predictor() -> None:
    assert evaluate_cog_tile_matrix_set("WebMercatorQuad").is_supported is True
    assert evaluate_cog_tile_matrix_set("GoogleMapsCompatible").is_supported is True
    bad_tms = evaluate_cog_tile_matrix_set("WorldCRS84Quad")
    assert (bad_tms.is_supported, bad_tms.code, bad_tms.promotion_process_id) == (
        False,
        "COG_UNSUPPORTED_TMS",
        "raster.resample",
    )

    base = CogMetadata(
        width=256, height=256, tile_width=256, tile_height=256, band_count=1, bits_per_sample=8,
        sample_format=1, pixel_type="uint8", compression="DEFLATE", predictor=1, photometric=1,
        planar_configuration=1, srid=3857, geo_transform=None, bounds=None, nodata=None,
        overviews=(CogOverviewLevel(0, 256, 256, 256, 256, (0,), (256,)),),
    )
    assert evaluate_cog_support(base, "png").is_supported is True
    assert evaluate_cog_support(replace(base, srid=4326), "png").code == "COG_UNSUPPORTED_CRS"
    assert evaluate_cog_support(replace(base, compression="LZMA"), "png").code == "COG_UNSUPPORTED_COMPRESSION"
    assert evaluate_cog_support(replace(base, predictor=3), "png").code == "COG_UNSUPPORTED_PREDICTOR"
    assert evaluate_cog_support(replace(base, planar_configuration=2), "png").code == "COG_UNSUPPORTED_PLANAR_LAYOUT"
    assert evaluate_cog_support(replace(base, overviews=()), "png").code == "COG_UNTILED_SOURCE"

    jpeg_meta = replace(base, compression="JPEG")
    assert evaluate_cog_support(jpeg_meta, "jpg").is_supported is True
    assert evaluate_cog_support(jpeg_meta, "png").code == "COG_JPEG_TRANSCODE_UNSUPPORTED"

    float_meta = replace(base, pixel_type="float32", bits_per_sample=32, sample_format=3)
    assert evaluate_cog_support(float_meta, "geotiff").is_supported is True
    assert evaluate_cog_support(float_meta, "png").code == "COG_UNSUPPORTED_OUTPUT_FORMAT"

    u8_pred = replace(base, predictor=2, compression="DEFLATE")
    assert list(decode_tile_bytes(zlib.compress(bytes([10, 5, 2, 1])), u8_pred, (4, 1))) == [10, 15, 17, 18]
    u16_pred = replace(base, pixel_type="uint16", bits_per_sample=16, predictor=2, compression="NONE")
    assert struct.unpack("<3H", decode_tile_bytes(struct.pack("<3H", 100, 20, 5), u16_pred, (3, 1))) == (100, 120, 125)
    assert parse_tiff_header(b"II" + struct.pack("<HHHQ", 43, 8, 0, 16)).is_bigtiff is True


def _managed_tile_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "/tiles/WebMercatorQuad/8/0/0.png" in url:
        return httpx.Response(200, content=b"\x89PNG\r\n\x1a\n", headers={"Content-Type": "image/png", "ETag": 'W/"etag-v1"'})
    if "/tiles/WebMercatorQuad/8/1/1.png" in url:
        return httpx.Response(
            501,
            headers={"Content-Type": "application/problem+json"},
            json={
                "type": "https://honua.io/problems/cog-unsupported-capability",
                "title": "Not Implemented",
                "status": 501,
                "detail": "Managed COG direct tile serving requires EPSG:3857 (found EPSG:4326).",
                "code": "COG_UNSUPPORTED_CRS",
                "disposition": "UnsupportedCrs",
                "promotion": {
                    "processId": "raster.resample",
                    "submitUrl": "/ogc/processes/processes/raster.resample/execution",
                    "guidance": "Promote this raster to an asynchronous GDAL geoprocessing job.",
                },
            },
        )
    return httpx.Response(
        413,
        headers={"Content-Type": "application/problem+json"},
        json={
            "type": "https://honua.io/problems/raster-budget-exceeded",
            "title": "Payload Too Large",
            "status": 413,
            "detail": "Requested tile exceeded synchronous decoded byte budget.",
            "code": "RASTER_BUDGET_EXCEEDED",
            "surface": "cog",
            "operation": "tile",
            "dimension": "maxDecodedBytes",
            "requested": 134217728,
            "limit": 67108864,
        },
    )


def test_managed_cog_tile_route_and_501_413_error_handling() -> None:
    with HonuaClient("https://honua.example", transport=httpx.MockTransport(_managed_tile_handler)) as client:
        cog = client.cog()
        tile = cog.tile(7, CogTileRequest(z=8, x=0, y=0, output_format="png"))
        assert tile.content.startswith(b"\x89PNG")
        assert tile.etag == 'W/"etag-v1"'
        assert cog.tile_bytes(7, CogTileRequest(z=8, x=0, y=0)) == tile.content

        with pytest.raises(HonuaCogUnsupportedError) as unsupported:
            cog.session(7).tile(CogTileRequest(z=8, x=1, y=1))
        assert (unsupported.value.status_code, unsupported.value.code, unsupported.value.disposition) == (
            501,
            "COG_UNSUPPORTED_CRS",
            "UnsupportedCrs",
        )
        assert unsupported.value.promotion is not None
        assert unsupported.value.promotion.process_id == "raster.resample"

        with pytest.raises(HonuaRasterBudgetError) as budget_err:
            cog.tile(7, CogTileRequest(z=8, x=2, y=2))
        assert (budget_err.value.status_code, budget_err.value.dimension, budget_err.value.surface) == (
            413,
            "maxDecodedBytes",
            "cog",
        )

        with pytest.raises(HonuaCogError) as bad_tms:
            cog.tile(7, CogTileRequest(z=8, x=0, y=0, tile_matrix_set="WorldCRS84Quad"))
        assert bad_tms.value.code == "unsupported-crs"


@pytest.mark.anyio
async def test_async_managed_cog_client_tile_route() -> None:
    transport = httpx.MockTransport(
        lambda _req: httpx.Response(200, content=b"\xff\xd8\xff", headers={"Content-Type": "image/jpeg"})
    )
    async with AsyncHonuaClient("https://honua.example", transport=transport) as client:
        data = await client.cog().tile_bytes(
            12,
            CogTileRequest(z=4, x=1, y=2, tile_matrix_set="GoogleMapsCompatible", output_format="jpg"),
        )
        assert data == b"\xff\xd8\xff"


def test_decode_tile_rejects_deflate_zip_bomb_and_unsupported_predictor() -> None:
    data = (FIXTURES / "cog_roster_z12_deflate.tif").read_bytes()
    log: list[dict[str, Any]] = []
    with CogSession.open("https://cdn.example/roster.tif", options=CogSessionOptions(transport=_range_transport(data, log))) as s:
        meta = s.inspect()
    bomb = zlib.compress(b"\x00" * 2_000_000)
    with pytest.raises(HonuaCogError) as bomb_err:
        decode_tile_bytes(bomb, meta, (4, 4))
    assert bomb_err.value.code == "byte-limit-exceeded"

    fp_meta = replace(meta, predictor=3)
    with pytest.raises(HonuaCogError) as pred_err:
        decode_tile_bytes(zlib.compress(b"\x00" * (4 * 4)), fp_meta, (4, 4))
    assert pred_err.value.code == "unsupported-format"


def test_read_window_checks_retained_tile_decoded_budget_before_fetching_tiles() -> None:
    data = (FIXTURES / "cog_roster_z12_deflate.tif").read_bytes()
    log: list[dict[str, Any]] = []
    transport = _range_transport(data, log)
    opts = CogSessionOptions(limits=CogTransferLimits(max_decoded_bytes=16_384), transport=transport)
    with CogSession.open("https://cdn.example/roster.tif", options=opts) as session:
        meta = session.inspect()
        assert meta.bounds is not None
        minx, miny, maxx, maxy = meta.bounds
        requests_after_inspect = len(log)
        with pytest.raises(HonuaCogError) as err:
            session.read_window((minx, miny, maxx, maxy), (32, 32))
        assert err.value.code == "byte-limit-exceeded"
        assert len(log) == requests_after_inspect
