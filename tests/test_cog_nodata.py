"""Pixels a COG does not contain are marked as missing, never returned as measured zeros."""

from __future__ import annotations

import math
import struct
from collections.abc import Sequence
from typing import Any

import pytest

from _cog_samples import TileLayout, range_transport, write_tiled_geotiff

from honua_sdk import AsyncCogSession, CogSession
from honua_sdk.cog import CogSessionOptions, CogWindowData, HonuaCogError

URL = "https://cdn.example/elevation.tif"
TILE = 16
FULL = (1000.0, 1680.0, 1320.0, 2000.0)
LEFT_HALF_OUTSIDE = (840.0, 1840.0, 1160.0, 2000.0)
"""32 by 16 pixels: 16 columns west of the image, then the first 16 of the image."""


def _elevation(
    tile_values: Sequence[float | None] = (100, 101, 102, None), *, code: str = "f", nodata: str | None = "-9999"
) -> bytes:
    """Write two rows of two tiles with one value each, where ``None`` is a tile the file leaves out."""
    tiles = [None if value is None else [value] * (TILE * TILE) for value in tile_values]
    return write_tiled_geotiff(tiles, TileLayout(code=code, tile_size=TILE, tiles_across=2, nodata=nodata))


def _read(payload: bytes, bbox: tuple[float, ...], size: tuple[int, int], **options: Any) -> CogWindowData:
    with CogSession.open(URL, options=CogSessionOptions(transport=range_transport(payload))) as session:
        return session.read_window(bbox, size, **options)


def _values(window: CogWindowData, code: str = "f") -> list[float]:
    return [value for (value,) in struct.iter_unpack(f"<{code}", window.raw_samples)]


def test_pixels_outside_the_image_get_the_declared_nodata_value() -> None:
    window = _read(_elevation(), LEFT_HALF_OUTSIDE, (32, 16))
    assert _values(window) == ([-9999.0] * 16 + [100.0] * 16) * 16
    assert list(window.valid_mask) == ([0] * 16 + [1] * 16) * 16
    assert window.nodata == -9999.0


def test_an_absent_tile_gets_the_declared_nodata_value() -> None:
    window = _read(_elevation(), FULL, (4, 4))
    assert _values(window) == [100, 100, 101, 101] * 2 + [102, 102, -9999, -9999] * 2
    assert list(window.valid_mask) == [1] * 8 + [1, 1, 0, 0] * 2


def test_a_window_that_misses_the_image_is_all_missing() -> None:
    window = _read(_elevation(), (0.0, 0.0, 100.0, 100.0), (2, 2))
    assert (_values(window), window.valid_mask) == ([-9999.0] * 4, bytes(4))


def test_stored_nodata_pixels_are_missing_too() -> None:
    window = _read(_elevation((-9999, 101, 102, 103)), FULL, (2, 2))
    assert list(window.valid_mask) == [0, 1, 1, 1]


def test_nan_nodata() -> None:
    window = _read(_elevation(nodata="nan"), FULL, (2, 2))
    values = _values(window)
    assert values[:3] == [100, 101, 102] and math.isnan(values[3])
    assert window.nodata is not None and math.isnan(window.nodata)
    assert list(window.valid_mask) == [1, 1, 1, 0]


@pytest.mark.parametrize(
    ("code", "text", "nodata"),
    [
        ("f", "-3.4028234663852886e+38", -3.4028234663852886e38),
        ("f", "0.1", struct.unpack("<f", struct.pack("<f", 0.1))[0]),
        ("d", "-1.7976931348623157e+308", -1.7976931348623157e308),
        ("h", "-32768", -32768),
        ("B", "255.0", 255),
        ("I", "4294967295", 4294967295),
    ],
)
def test_nodata_is_the_value_the_pixels_hold(code: str, text: str, nodata: float) -> None:
    window = _read(_elevation(code=code, nodata=text), FULL, (2, 2))
    assert (window.nodata, _values(window, code)[3], window.valid_mask[3]) == (nodata, nodata, 0)


@pytest.mark.parametrize("nodata", [None, "-9999", "0.5", "unknown", "1e400"])
@pytest.mark.parametrize("bbox", [FULL, (900.0, 1900.0, 1100.0, 2000.0)], ids=["absent tile", "outside"])
def test_a_gap_without_a_usable_nodata_value_needs_a_fill_value(nodata: str | None, bbox: tuple[float, ...]) -> None:
    payload = _elevation(code="B", nodata=nodata)
    log: list[dict[str, Any]] = []
    with CogSession.open(URL, options=CogSessionOptions(transport=range_transport(payload, log))) as session:
        session.inspect()
        requests_before_the_read = len(log)
        with pytest.raises(HonuaCogError, match="fill_value") as error:
            session.read_window(bbox, (2, 2))
        assert (error.value.code, len(log)) == ("nodata-undeclared", requests_before_the_read)


def test_fill_value_marks_only_the_gaps() -> None:
    window = _read(_elevation((0, 1, 2, None), code="B", nodata=None), FULL, (2, 2), fill_value=0)
    assert (_values(window, "B"), list(window.valid_mask), window.nodata) == ([0, 1, 2, 0], [1, 1, 1, 0], 0)


def test_a_complete_window_needs_no_nodata_value() -> None:
    for options in ({}, {"fill_value": 7}):
        window = _read(_elevation((100, 101, 102, 103), nodata=None), FULL, (2, 2), **options)
        assert (_values(window), window.valid_mask, window.nodata) == ([100, 101, 102, 103], b"\1" * 4, None)


@pytest.mark.parametrize("fill_value", [-1, 256, 1.5, math.nan, math.inf])
def test_a_fill_value_the_pixels_cannot_hold_is_refused(fill_value: float) -> None:
    with pytest.raises(ValueError, match="uint8"):
        _read(_elevation(code="B", nodata=None), FULL, (2, 2), fill_value=fill_value)


def test_a_fill_value_cannot_contradict_the_file() -> None:
    assert _read(_elevation(), FULL, (2, 2), fill_value=-9999).nodata == -9999
    with pytest.raises(ValueError, match="declares nodata -9999"):
        _read(_elevation(), FULL, (2, 2), fill_value=0)


@pytest.mark.anyio
async def test_async_session_marks_missing_pixels() -> None:
    options = CogSessionOptions(transport=range_transport(_elevation()))
    async with AsyncCogSession.open(URL, options=options) as session:
        window = await session.read_window(FULL, (2, 2))
    assert (_values(window), list(window.valid_mask)) == ([100, 101, 102, -9999], [1, 1, 1, 0])


@pytest.mark.parametrize("first_tile", [100, None], ids=["complete", "absent tile"])
def test_half_outside_window_equals_a_reference_reader(first_tile: float | None) -> None:
    rasterio_io = pytest.importorskip("rasterio.io")
    windows = pytest.importorskip("rasterio.windows")
    payload = _elevation((first_tile, 101, 102, 103))
    window = _read(payload, LEFT_HALF_OUTSIDE, (32, 16))
    with rasterio_io.MemoryFile(payload) as file, file.open() as dataset:
        area = windows.Window(-16, 0, 32, 16)
        expected, nodata = dataset.read(window=area, boundless=True), dataset.nodata
    assert window.to_numpy().tolist() == expected.tolist()
    assert window.nodata == nodata
    assert (window.to_valid_mask() == (expected != -9999)).all()


def test_raster_export_carries_the_nodata_value() -> None:
    pytest.importorskip("rioxarray")
    rasterio_io = pytest.importorskip("rasterio.io")
    raster = _read(_elevation(), LEFT_HALF_OUTSIDE, (32, 16)).to_rioxarray()
    assert raster.rio.nodata == -9999
    assert float(raster.where(raster != raster.rio.nodata).mean()) == 100.0
    with rasterio_io.MemoryFile() as file:
        raster.rio.to_raster(file.name, driver="GTiff")
        with file.open() as written:
            assert written.nodata == -9999
            assert int((written.read_masks(1) == 0).sum()) == 16 * 16
