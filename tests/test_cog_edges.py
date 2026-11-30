"""Edge-case coverage tests for COG transport/TIFF/window guards and coverage query validation."""

from __future__ import annotations

import struct
import sys
import types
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
    HonuaError,
    HonuaHttpError,
    HonuaTransportError,
)
from honua_sdk.cog import (
    CogMetadata,
    CogOverviewLevel,
    CogSessionOptions,
    CogTileRequest,
    CogTransferLimits,
    HonuaCogError,
    evaluate_cog_support,
)
from honua_sdk._cog_tiff import parse_ifd_chain, parse_tiff_header
from honua_sdk._cog_transport import RangeLedgerTracker, RangeRequestMeta, build_cloud_raster_tile_path
from honua_sdk._cog_window import decode_tile_bytes, plan_window_read
from honua_sdk.protocols._coverage_parsers import (
    build_coverage_result,
    normalize_coverage_domain_set,
    normalize_coverage_range_type,
    parse_wcs_coverage_descriptions,
)
from honua_sdk.protocols._coverage_query import (
    build_ogc_coverage_query,
    build_wcs_capabilities_query,
    build_wcs_describe_query,
    build_wcs_get_coverage_query,
)
from honua_sdk.protocols.coverages import (
    CoverageAxisSubset,
    CoverageRequest,
    WcsCapabilitiesRequest,
    WcsGetCoverageRequest,
)

FIXTURES = Path(__file__).parent / "fixtures" / "raster"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_cog_transport_and_session_edge_guards() -> None:
    with pytest.raises(ValueError, match="url.*cloud_raster_id"):
        CogSession()
    with pytest.raises(TypeError, match="httpx.Client"):
        CogSession.open("https://cdn.example/a.tif", options=CogSessionOptions(client=object()))
    with pytest.raises(TypeError, match="httpx.BaseTransport"):
        CogSession.open("https://cdn.example/a.tif", options=CogSessionOptions(transport=object()))

    with httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(404))) as ext_client:
        with CogSession.open("https://cdn.example/a.tif", options=CogSessionOptions(client=ext_client)) as sess:
            with pytest.raises(HonuaHttpError):
                sess.inspect()

    def boom(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with CogSession.open("https://cdn.example/a.tif", options=CogSessionOptions(transport=httpx.MockTransport(boom))) as s:
        with pytest.raises(HonuaTransportError):
            s.inspect()

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(lambda _r: httpx.Response(200))) as client:
        bound = client.cog().session(1)
        with pytest.raises(HonuaCogError) as err:
            bound.inspect()
        assert err.value.code == "invalid-candidate"

    with CogSession.open("https://cdn.example/a.tif") as url_only:
        with pytest.raises(HonuaCogError) as err:
            url_only.tile(CogTileRequest(z=0, x=0, y=0))
        assert err.value.code == "invalid-candidate"

    tracker = RangeLedgerTracker(
        CogTransferLimits(max_range_bytes=16, max_metadata_requests=1, max_window_requests=1, max_metadata_bytes=8, max_window_bytes=8, max_total_bytes=10)
    )
    with pytest.raises(HonuaCogError, match="invalid-range"):
        tracker.prepare_range("metadata", -1, 4)
    with pytest.raises(HonuaCogError, match="max_range_bytes"):
        tracker.prepare_range("metadata", 0, 32)
    meta, _ = tracker.prepare_range("metadata", 0, 4)
    with pytest.raises(HonuaCogError, match="range-overflow"):
        tracker.consume_response(meta, httpx.Response(206, content=b"123456", headers={"Content-Range": "bytes 0-5/100"}))
    with pytest.raises(HonuaCogError, match="does not match offset"):
        tracker.consume_response(meta, httpx.Response(206, content=b"1234", headers={"Content-Range": "bytes 4-7/100"}))
    tracker.consume_response(meta, httpx.Response(206, content=b"1234", headers={"Content-Range": "bytes 0-3/100"}))
    with pytest.raises(HonuaCogError, match="Metadata range request limit"):
        tracker.prepare_range("metadata", 4, 4)

    w_meta = RangeRequestMeta(sequence=2, purpose="window", offset=0, length=10)
    with pytest.raises(HonuaCogError, match="window byte limit"):
        tracker.consume_response(w_meta, httpx.Response(206, content=b"0123456789", headers={"Content-Range": "bytes 0-9/100"}))

    for bad_args in (
        (0, CogTileRequest(z=0, x=0, y=0)),
        (1, CogTileRequest(z=0, x=0, y=0, output_format="bmp")),
        (1, CogTileRequest(z=31, x=0, y=0)),
        (1, CogTileRequest(z=1, x=5, y=0)),
    ):
        with pytest.raises(ValueError):
            build_cloud_raster_tile_path(*bad_args)


def test_cog_tiff_and_window_edge_cases() -> None:
    with pytest.raises(HonuaCogError, match="shorter than 8 bytes"):
        parse_tiff_header(b"II*")
    with pytest.raises(HonuaCogError, match="not a valid TIFF"):
        parse_tiff_header(b"XX\x2a\x00\x08\x00\x00\x00")
    with pytest.raises(HonuaCogError, match="Unsupported TIFF magic"):
        parse_tiff_header(b"II" + struct.pack("<HI", 99, 8))
    with pytest.raises(HonuaCogError, match="BigTIFF header"):
        parse_tiff_header(b"II" + struct.pack("<HI", 43, 8))
    with pytest.raises(HonuaCogError, match="no TIFF Image File Directories"):
        parse_ifd_chain(b"II" + struct.pack("<HI", 42, 0))

    base_lvl = CogOverviewLevel(0, 128, 128, 128, 128, (0,), (128,))
    meta = CogMetadata(
        width=128, height=128, tile_width=128, tile_height=128, band_count=1, bits_per_sample=8,
        sample_format=1, pixel_type="uint8", compression="LZW", predictor=1, photometric=1,
        planar_configuration=1, srid=3857, geo_transform=None, bounds=None, nodata=None, overviews=(base_lvl,),
    )
    with pytest.raises(HonuaCogError, match="lacks georeferencing"):
        plan_window_read(meta, (0.0, 0.0, 1.0, 1.0), (4, 4))
    rotated = replace(meta, geo_transform=(0.0, 1.0, 0.5, 10.0, 0.0, -1.0))
    with pytest.raises(HonuaCogError, match="Rotated"):
        plan_window_read(rotated, (0.0, 0.0, 1.0, 1.0), (4, 4))
    with pytest.raises(HonuaCogError, match=r"honua-sdk\[raster\]"):
        decode_tile_bytes(b"abc", meta, (4, 4))
    with pytest.raises(HonuaCogError, match="shorter than expected"):
        decode_tile_bytes(b"ab", replace(meta, compression="NONE"), (4, 4))
    bad_jpeg = replace(meta, compression="JPEG", bits_per_sample=16)
    assert evaluate_cog_support(bad_jpeg, "jpg").code == "COG_UNSUPPORTED_JPEG_LAYOUT"


@pytest.mark.anyio
async def test_async_cog_client_helpers() -> None:
    fixture_bytes = (FIXTURES / "cog_roster_z12_deflate.tif").read_bytes()

    def range_handler(request: httpx.Request) -> httpx.Response:
        start_s, end_s = request.headers["range"].removeprefix("bytes=").split("-", 1)
        start, end = int(start_s), min(int(end_s), len(fixture_bytes) - 1)
        return httpx.Response(206, content=fixture_bytes[start : end + 1], headers={"Content-Range": f"bytes {start}-{end}/{len(fixture_bytes)}"})

    async with AsyncHonuaClient("https://honua.example", transport=httpx.MockTransport(lambda _r: httpx.Response(200))) as client:
        cog = client.cog()
        opts = CogSessionOptions(transport=httpx.MockTransport(range_handler), limits=CogTransferLimits(initial_header_bytes=1200))
        async with cog.open_url("https://cdn.example/c.tif", options=opts) as sess:
            support = await sess.check_support("png")
            assert support.is_supported is True
            assert cog.check_support(await sess.inspect(), "png").is_supported is True
        async with cog.open_stac_asset({"href": "https://cdn.example/c.tif"}, options=opts) as stac_sess:
            assert (await stac_sess.inspect()).width == 512
        with pytest.raises(ValueError):
            AsyncCogSession()


def test_coverage_query_and_parser_edge_cases() -> None:
    params, accept, _ = build_ogc_coverage_query(CoverageRequest(resolution=(30.0, 30.0), response_format="png"))
    assert params["resolution"] == "30.0,30.0"
    assert params["f"] == "png"
    assert accept == "image/png"

    caps_params = build_wcs_capabilities_query(
        WcsCapabilitiesRequest(accept_versions=("2.0.1",), accept_formats=("application/xml",))
    )
    assert caps_params["ACCEPTVERSIONS"] == "2.0.1"
    assert caps_params["ACCEPTFORMATS"] == "application/xml"

    with pytest.raises(ValueError, match="at least one coverage ID"):
        build_wcs_describe_query([])
    with pytest.raises(ValueError, match="allow_full_coverage"):
        build_wcs_get_coverage_query("cov", WcsGetCoverageRequest())
    with pytest.raises(ValueError, match="Unsupported WCS"):
        build_wcs_get_coverage_query("cov", WcsGetCoverageRequest(allow_full_coverage=True, response_format="image/bmp"))
    with pytest.raises(ValueError, match="four finite numbers"):
        build_ogc_coverage_query(CoverageRequest(bbox=(0.0, 1.0)))
    with pytest.raises(ValueError, match="Invalid coverage axis name"):
        build_ogc_coverage_query(CoverageRequest(subsets=(CoverageAxisSubset("bad axis!", 1),)))
    with pytest.raises(ValueError, match="Scale sizes must be integers"):
        build_wcs_get_coverage_query("cov", WcsGetCoverageRequest(scale_size={"x": 0}))
    with pytest.raises(ValueError, match="positive integer"):
        build_ogc_coverage_query(CoverageRequest(allow_full_coverage=True, max_response_bytes=0))

    wcs_params, _, _ = build_wcs_get_coverage_query(
        "cov",
        WcsGetCoverageRequest(scale_factor=2.0, datetime="2026-01-01T00:00:00Z"),
    )
    assert wcs_params["SCALEFACTOR"] == "2.0"
    assert wcs_params["DATETIME"] == "2026-01-01T00:00:00Z"

    grid_only = normalize_coverage_domain_set({"id": "g", "grid": {"axisLabels": ["lon", "lat"]}})
    assert [a.name for a in grid_only.axes] == ["lon", "lat"]
    rt = normalize_coverage_range_type("g", {"properties": {"b1": "non-mapping"}})
    assert rt.fields[0].name == "b1"

    with pytest.raises(HonuaError, match="omitted CoverageId"):
        parse_wcs_coverage_descriptions("<wcs:CoverageDescription></wcs:CoverageDescription>")
    with pytest.raises(HonuaError, match="returned XML instead of a binary coverage"):
        build_coverage_result(httpx.Response(200, text="<root/>", headers={"Content-Type": "application/xml"}), "image/tiff", 1024)


def _install_fake_raster_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeArray:
        def __init__(self, data: bytes, shape: tuple[int, ...] = (16,)) -> None:
            self.data, self.shape = data, shape

        def reshape(self, shape: tuple[int, ...]) -> FakeArray:
            return FakeArray(self.data, shape)

        def copy(self) -> FakeArray:
            return FakeArray(self.data, self.shape)

        def astype(self, _dtype: Any) -> FakeArray:
            return self

    class FakeCoordArray(list[float]):
        def __add__(self, delta: object) -> list[float]:
            offset = float(delta) if isinstance(delta, (int, float)) else 0.0
            return [v + offset for v in self]

        def __sub__(self, delta: object) -> list[float]:
            offset = float(delta) if isinstance(delta, (int, float)) else 0.0
            return [v - offset for v in self]

    class FakeDataArray:
        def __init__(self, data: Any, dims: Any, coords: Any) -> None:
            self.data, self.dims, self.coords = data, dims, coords
            self.transform: Any = None
            self.crs: str | None = None
            self.rio = self

        def write_transform(self, transform: Any) -> FakeDataArray:
            self.transform = transform
            return self

        def write_crs(self, crs: str) -> FakeDataArray:
            self.crs = crs
            return self

    fake_np = types.ModuleType("numpy")
    fake_np.dtype = lambda code: code  # type: ignore[attr-defined]
    fake_np.frombuffer = lambda buf, dtype=None: FakeArray(buf)  # type: ignore[attr-defined]
    fake_np.linspace = lambda start, _stop, num, endpoint=True: FakeCoordArray([float(start)] * num)  # type: ignore[attr-defined]
    fake_xr = types.ModuleType("xarray")
    fake_xr.DataArray = FakeDataArray  # type: ignore[attr-defined]
    fake_transform = types.ModuleType("rasterio.transform")
    fake_transform.from_bounds = lambda *args: ("affine", args)  # type: ignore[attr-defined]
    for name, mod in (
        ("numpy", fake_np),
        ("xarray", fake_xr),
        ("rasterio", types.ModuleType("rasterio")),
        ("rasterio.transform", fake_transform),
        ("rioxarray", types.ModuleType("rioxarray")),
    ):
        monkeypatch.setitem(sys.modules, name, mod)


def test_cog_window_to_numpy_and_rioxarray_adapters(monkeypatch: pytest.MonkeyPatch) -> None:
    fixture_bytes = (FIXTURES / "cog_roster_z12_deflate.tif").read_bytes()

    def range_handler(request: httpx.Request) -> httpx.Response:
        start_s, end_s = request.headers["range"].removeprefix("bytes=").split("-", 1)
        start, end = int(start_s), min(int(end_s), len(fixture_bytes) - 1)
        return httpx.Response(206, content=fixture_bytes[start : end + 1], headers={"Content-Range": f"bytes {start}-{end}/{len(fixture_bytes)}"})

    opts = CogSessionOptions(transport=httpx.MockTransport(range_handler), limits=CogTransferLimits(initial_header_bytes=1200))
    with CogSession.open("https://cdn.example/cog.tif", options=opts) as session:
        meta = session.inspect()
        assert meta.bounds is not None
        window = session.read_window(meta.bounds, (4, 4))

    _install_fake_raster_stack(monkeypatch)
    assert window.to_numpy().shape == (1, 4, 4)
    assert window.__array__("float32").shape == (1, 4, 4)
    da = window.to_rioxarray()
    assert (da.dims, da.crs, da.transform[0]) == (("band", "y", "x"), "EPSG:3857", "affine")


def test_cog_security_streaming_dos_and_fail_closed_decoding() -> None:
    with pytest.raises(HonuaCogError) as userinfo_err:
        CogSession.open("https://alice:topsecret@cdn.example/dem.tif")
    assert userinfo_err.value.code == "unsafe-asset-url"
    assert "topsecret" not in str(userinfo_err.value)

    with pytest.raises(ValueError, match="Refusing to send credentials over plain HTTP"):
        CogSession.open(
            "http://cdn.example/dem.tif",
            options=CogSessionOptions(headers={"Authorization": "Bearer secret"}),
        )
    with CogSession.open(
        "http://127.0.0.1:8080/dem.tif",
        options=CogSessionOptions(headers={"Authorization": "Bearer local"}),
    ) as local_sess:
        assert local_sess.transfer().requests == 0

    class BoomStream(httpx.SyncByteStream):
        def __iter__(self):
            raise AssertionError("Body must not be read for rejected HTTP 200 responses")

    no_read_transport = httpx.MockTransport(lambda _r: httpx.Response(200, stream=BoomStream()))
    with CogSession.open("https://cdn.example/a.tif", options=CogSessionOptions(transport=no_read_transport)) as sess:
        with pytest.raises(HonuaCogError) as whole_err:
            sess.inspect()
        assert whole_err.value.code == "whole-file-disallowed"

    chunks_read = 0

    class OverflowStream(httpx.SyncByteStream):
        def __iter__(self):
            nonlocal chunks_read
            for _ in range(100):
                chunks_read += 1
                yield b"x" * 16

    overflow_transport = httpx.MockTransport(
        lambda _r: httpx.Response(206, stream=OverflowStream(), headers={"Content-Range": "bytes 0-15/1000"})
    )
    with CogSession.open(
        "https://cdn.example/a.tif",
        options=CogSessionOptions(transport=overflow_transport, limits=CogTransferLimits(initial_header_bytes=16)),
    ) as sess:
        with pytest.raises(HonuaCogError) as ov_err:
            sess.inspect()
        assert ov_err.value.code == "range-overflow"
    assert chunks_read == 2


def test_cog_fail_closed_planar_big_endian_and_empty_extension() -> None:
    base_lvl = CogOverviewLevel(0, 4, 4, 4, 4, (0,), (16,))
    planar2 = CogMetadata(
        width=4, height=4, tile_width=4, tile_height=4, band_count=3, bits_per_sample=8,
        sample_format=1, pixel_type="uint8", compression="NONE", predictor=1, photometric=2,
        planar_configuration=2, srid=3857, geo_transform=None, bounds=None, nodata=None, overviews=(base_lvl,),
    )
    with pytest.raises(HonuaCogError, match="PlanarConfiguration=2"):
        decode_tile_bytes(bytes(48), planar2, (4, 4))

    # Big-endian multi-byte TIFF fails closed in parse_ifd_chain.
    be_ifd = b"MM" + struct.pack(">HI", 42, 8) + struct.pack(">H", 5)
    for tag, val in ((256, 4), (257, 4), (258, 16), (322, 4), (323, 4)):
        be_ifd += struct.pack(">HHII", tag, 3, 1, val << 16)
    be_ifd += struct.pack(">I", 0)
    with pytest.raises(HonuaCogError, match="Big-endian multi-byte"):
        parse_ifd_chain(be_ifd)

    # Empty 0-byte header extension fails immediately instead of looping.
    fixture_bytes = (FIXTURES / "cog_roster_z12_deflate.tif").read_bytes()
    calls = 0

    def truncated_ext(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(206, content=fixture_bytes[:256], headers={"Content-Range": "bytes 0-255/2433"})
        return httpx.Response(206, content=b"", headers={"Content-Range": "bytes 256-256/2433"})

    with CogSession.open(
        "https://cdn.example/a.tif",
        options=CogSessionOptions(transport=httpx.MockTransport(truncated_ext), limits=CogTransferLimits(initial_header_bytes=256)),
    ) as sess:
        with pytest.raises(HonuaCogError, match="returned no bytes"):
            sess.inspect()
    assert calls == 2
