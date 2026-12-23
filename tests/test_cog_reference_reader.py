"""Windows of real GeoTIFFs equal what a reference reader returns, cell by cell."""

from __future__ import annotations

from typing import Any

import pytest

from _cog_samples import range_transport
from _optional_libraries import use_only_decoder

from honua_sdk import CogSession
from honua_sdk.cog import CogSessionOptions, CogWindowData
from honua_sdk.errors import HonuaCogError

numpy = pytest.importorskip("numpy")
rasterio = pytest.importorskip("rasterio")
rasterio_io = pytest.importorskip("rasterio.io")
rasterio_transform = pytest.importorskip("rasterio.transform")
Affine = rasterio_transform.Affine

WIDTH, HEIGHT = 300, 260
_ORIGIN = (500_000.0, 4_200_000.0)


def _pixels(dtype: str, bands: int) -> Any:
    rows, cols = numpy.mgrid[0:HEIGHT, 0:WIDTH]
    return numpy.stack([(rows * 3 + cols * 5 + band * 11) % 251 for band in range(bands)]).astype(dtype)


def _write(pixels: Any, *, tags: dict[str, str] | None = None, mask: Any = None, **profile: Any) -> bytes:
    driver = profile.setdefault("driver", "COG")
    options = {"tiled": True, "blockxsize": 128, "blockysize": 128, "interleave": "pixel"} if driver == "GTiff" else {"blocksize": 128}
    options |= {"crs": "EPSG:32610", "transform": rasterio_transform.from_origin(*_ORIGIN, 10, 10)} | profile
    with rasterio_io.MemoryFile() as file:
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), file.open(
            width=WIDTH, height=HEIGHT, count=len(pixels), dtype=pixels.dtype, **options
        ) as dataset:
            dataset.write(pixels)
            dataset.update_tags(**(tags or {}))
            if mask is not None:
                dataset.write_mask(mask)
        return bytes(file.getbuffer())


def _open(payload: bytes) -> CogSession:
    return CogSession.open("https://cdn.example/a.tif", options=CogSessionOptions(transport=range_transport(payload)))


def _read_all(payload: bytes) -> tuple[CogWindowData, Any]:
    """Return the whole image as this package reads it, and as the reference reader does."""
    with rasterio_io.MemoryFile(payload) as file, file.open() as dataset:
        expected, bounds = dataset.read(), tuple(dataset.bounds)
    with _open(payload) as session:
        return session.read_window(bounds, (WIDTH, HEIGHT)), expected


@pytest.mark.parametrize("compress", ["NONE", "DEFLATE", "LZW", "ZSTD", "WEBP"])
def test_each_compression(compress: str) -> None:
    options = {"webp_lossless": True} if compress == "WEBP" else {}
    window, expected = _read_all(_write(_pixels("uint8", 3), driver="GTiff", compress=compress, **options))
    assert (window.to_numpy() == expected).all()


@pytest.mark.parametrize("dtype", ["uint8", "int8", "uint16", "int16", "uint32", "int32", "float32", "float64"])
@pytest.mark.parametrize("compress", ["DEFLATE", "LZW"])
def test_each_pixel_type_with_and_without_a_predictor(dtype: str, compress: str) -> None:
    predictors = [1, 3] if dtype.startswith("float") else [1, 2]
    for predictor in predictors:
        payload = _write(_pixels(dtype, 2), driver="GTiff", compress=compress, predictor=predictor)
        window, expected = _read_all(payload)
        assert (window.pixel_type, window.to_numpy().dtype) == (dtype, dtype)
        assert (window.to_numpy() == expected).all(), predictor


def test_a_reduced_window_comes_from_the_overview() -> None:
    payload = _write(_pixels("uint8", 1), overview_resampling="nearest")
    with rasterio_io.MemoryFile(payload) as file:
        with file.open() as dataset:
            assert dataset.overviews(1)[0] == 2
            bounds = tuple(dataset.bounds)
        with file.open(overview_level=0) as overview:
            expected = overview.read()
    with _open(payload) as session:
        window = session.read_window(bounds, (expected.shape[2], expected.shape[1]))
    assert (window.to_numpy() == expected).all()


def test_a_reduced_window_takes_the_pixel_nearest_to_each_centre() -> None:
    payload = _write(_pixels("uint8", 1), driver="GTiff")
    with rasterio_io.MemoryFile(payload) as file, file.open() as dataset:
        expected, bounds = dataset.read(out_shape=(1, HEIGHT // 4, WIDTH // 3)), tuple(dataset.bounds)
    with _open(payload) as session:
        window = session.read_window(bounds, (WIDTH // 3, HEIGHT // 4))
    assert (window.to_numpy() == expected).all()


def test_an_export_keeps_the_position_of_every_pixel() -> None:
    pytest.importorskip("rioxarray")
    window, expected = _read_all(_write(_pixels("float32", 1), nodata=-9999.0))
    raster = window.to_rioxarray()
    assert (raster.values == expected).all()
    assert (float(raster.x[0]), float(raster.y[0])) == (_ORIGIN[0] + 5, _ORIGIN[1] - 5)
    assert (raster.rio.crs.to_epsg(), raster.rio.nodata) == (32610, -9999)


@pytest.mark.parametrize("library", ["imagecodecs", "PIL", "rasterio"])
@pytest.mark.parametrize("photometric", ["YCBCR", "RGB"])
def test_jpeg_tiles_with_shared_tables(monkeypatch: pytest.MonkeyPatch, library: str, photometric: str) -> None:
    stored_in_each_tile, shared_quantization, shared_tables = 0, 1, 3
    files = []
    for tables_mode in (stored_in_each_tile, shared_quantization, shared_tables):
        options = {"compress": "JPEG", "photometric": photometric, "jpegtablesmode": tables_mode}
        payload = _write(_pixels("uint8", 3), driver="GTiff", **options)
        with rasterio_io.MemoryFile(payload) as file, file.open() as dataset:
            files.append((payload, dataset.read()))
    use_only_decoder(monkeypatch, library)
    for payload, expected in files:
        with _open(payload) as session:
            window = session.read_window(session.inspect().bounds, (WIDTH, HEIGHT))
        assert numpy.abs(window.to_numpy().astype(int) - expected).mean() < 6


def test_a_jpeg_overview_is_decoded_with_its_own_tables() -> None:
    payload = _write(_pixels("uint8", 3), compress="JPEG", quality=95, overview_quality=30, overview_resampling="nearest")
    with rasterio_io.MemoryFile(payload) as file:
        with file.open() as dataset:
            bounds = tuple(dataset.bounds)
        with file.open(overview_level=0) as overview:
            expected = overview.read()
    with _open(payload) as session:
        tables = [level.jpeg_tables for level in session.inspect().overviews]
        window = session.read_window(bounds, (expected.shape[2], expected.shape[1]))
    assert tables[0] != tables[1]
    assert numpy.abs(window.to_numpy().astype(int) - expected).mean() < 6


def _west_hidden() -> Any:
    """Return a mask that hides an edge inside a byte of the mask and inside a tile."""
    mask = numpy.full((HEIGHT, WIDTH), 255, dtype="uint8")
    mask[:, :101] = 0
    return mask


def test_pixels_hidden_by_an_internal_mask_are_missing() -> None:
    mask = numpy.full((HEIGHT, WIDTH), 255, dtype="uint8")
    mask[:, :100] = 0
    window, _ = _read_all(_write(_pixels("uint8", 1), driver="GTiff", mask=mask))
    assert (window.to_valid_mask()[0] == (mask == 255)).all()


@pytest.mark.parametrize(("declared", "options"), [({}, {"fill_value": 255}), ({"nodata": 255}, {})])
def test_masked_pixels_get_the_nodata_value(declared: dict[str, Any], options: dict[str, Any]) -> None:
    mask, pixels = _west_hidden(), _pixels("uint8", 3)
    payload = _write(pixels, driver="GTiff", mask=mask, **declared)
    with _open(payload) as session:
        window = session.read_window(session.inspect().bounds, (WIDTH, HEIGHT), **options)
    assert window.nodata == 255
    assert (window.to_valid_mask() == (mask == 255)).all()
    assert (window.to_numpy() == numpy.where(mask == 255, pixels, 255)).all()


def test_an_export_refuses_to_drop_the_mask() -> None:
    window, expected = _read_all(_write(_pixels("uint8", 1), driver="GTiff", mask=_west_hidden()))
    assert window.nodata is None
    assert (window.to_numpy() == expected).all()
    pytest.importorskip("rioxarray")
    with pytest.raises(HonuaCogError, match="fill_value") as refused:
        window.to_rioxarray()
    assert refused.value.code == "nodata-undeclared"


def test_a_window_without_hidden_pixels_has_no_gaps() -> None:
    payload = _write(_pixels("uint8", 1), driver="GTiff", mask=_west_hidden())
    with _open(payload) as session:
        west, south, east, north = session.inspect().bounds
        window = session.read_window((west + 1010, south, east, north), (WIDTH - 101, HEIGHT), fill_value=0)
    assert (window.nodata, window.to_valid_mask().all()) == (None, True)


def test_a_reduced_window_uses_the_mask_of_its_overview() -> None:
    payload = _write(_pixels("uint8", 3), compress="JPEG", mask=_west_hidden(), overview_resampling="nearest")
    with rasterio_io.MemoryFile(payload) as file:
        with file.open() as dataset:
            bounds = tuple(dataset.bounds)
        with file.open(overview_level=0) as overview:
            expected = overview.dataset_mask()
    height, width = expected.shape
    with _open(payload) as session:
        assert all(level.mask is not None for level in session.inspect().overviews)
        window = session.read_window(bounds, (width, height))
    assert (window.to_valid_mask()[0] == (expected == 255)).all()


def test_a_file_registered_to_pixel_centres() -> None:
    payload = _write(_pixels("uint8", 1), driver="GTiff", tags={"AREA_OR_POINT": "Point"})
    with rasterio_io.MemoryFile(payload) as file, file.open() as dataset:
        bounds = tuple(dataset.bounds)
    with _open(payload) as session:
        assert session.inspect().bounds == pytest.approx(bounds)


@pytest.mark.parametrize("registration", ["Area", "Point"])
def test_a_rotated_file_states_its_extent_and_refuses_a_window(registration: str) -> None:
    transform = Affine.translation(*_ORIGIN) * Affine.rotation(30) * Affine.scale(10, -10)
    payload = _write(_pixels("uint8", 1), driver="GTiff", transform=transform, tags={"AREA_OR_POINT": registration})
    corners = [transform @ (col, row) for col in (0, WIDTH) for row in (0, HEIGHT)]
    xs, ys = zip(*corners, strict=True)
    with _open(payload) as session:
        metadata = session.inspect()
        assert metadata.bounds == pytest.approx((min(xs), min(ys), max(xs), max(ys)))
        with pytest.raises(HonuaCogError, match=r"Rotated .* Warp the file to a north-up grid") as refused:
            session.read_window(metadata.bounds, (WIDTH, HEIGHT))
    assert refused.value.code == "unsupported-extent"
