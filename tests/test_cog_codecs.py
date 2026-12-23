"""Tests for lean top-level namespace and real-world COG codec / Predictor=3 support."""

from __future__ import annotations

import io
import struct
import zlib
from typing import Any

import pytest

from _optional_libraries import DECODER_LIBRARIES, hide_libraries, use_only_decoder

import honua_sdk
from honua_sdk._cog_codecs import TileDecodeSpec, _build_single_strip_tiff, _call_bounded_imagecodecs_bytes
from honua_sdk._cog_tiff import parse_tiff_header
from honua_sdk._cog_window import decode_mask_tile, decode_tile_bytes
from honua_sdk.cog import (
    LOCAL_OPTIONAL_CODEC_COMPRESSIONS,
    LOCAL_PURE_PYTHON_COMPRESSIONS,
    SERVER_SUPPORTED_COMPRESSIONS,
    SUPPORTED_COMPRESSIONS,
    CogMask,
    CogMetadata,
    CogOverviewLevel,
    HonuaCogError,
)
from honua_sdk.protocols import coverages as coverages_mod


def _make_meta(compression: str = "DEFLATE", pixel_type: str = "float32", **overrides: Any) -> CogMetadata:
    bps = {"uint8": 8, "float32": 32, "float64": 64}[pixel_type]
    sample_fmt = 3 if pixel_type.startswith("float") else 1
    defaults: dict[str, Any] = {
        "width": 4,
        "height": 2,
        "tile_width": 4,
        "tile_height": 2,
        "band_count": 1,
        "bits_per_sample": bps,
        "sample_format": sample_fmt,
        "pixel_type": pixel_type,
        "compression": compression,
        "predictor": 1,
        "photometric": 1,
        "planar_configuration": 1,
        "srid": 3857,
        "geo_transform": (0.0, 1.0, 0.0, 2.0, 0.0, -1.0),
        "bounds": (0.0, 0.0, 4.0, 2.0),
        "nodata": None,
        "overviews": (CogOverviewLevel(0, 4, 2, 4, 2, (0,), (0,)),),
    }
    defaults.update(overrides)
    return CogMetadata(**defaults)


def _encode_fp_predictor3(values: list[float], meta: CogMetadata, fmt: str) -> bytes:
    """Reference TIFF Technical Note 3 floating-point horizontal differencing encoder."""
    bps_bytes = struct.calcsize(f">{fmt}")
    bands = meta.band_count
    row_samples = meta.tile_width * bands
    out = bytearray()
    for row_idx in range(meta.tile_height):
        row_vals = values[row_idx * row_samples : (row_idx + 1) * row_samples]
        be_bytes = [struct.pack(f">{fmt}", v) for v in row_vals]
        planes = bytearray()
        for plane_idx in range(bps_bytes):
            for sample_bytes in be_bytes:
                planes.append(sample_bytes[plane_idx])
        diffed = bytearray(planes)
        for idx in range(len(planes) - 1, bands - 1, -1):
            diffed[idx] = (planes[idx] - planes[idx - bands]) & 0xFF
        out.extend(diffed)
    return bytes(out)


def test_top_level_namespace_stays_lean_and_submodules_hold_details() -> None:
    top_exports = set(honua_sdk.__all__)
    for core_name in ("CogSession", "AsyncCogSession", "CogClient", "AsyncCogClient", "HonuaRasterBudgetError"):
        assert core_name in top_exports

    for internal_or_detail in (
        "DEFAULT_PROMOTION_PROCESS_ID",
        "SUPPORTED_COMPRESSIONS",
        "SERVER_SUPPORTED_COMPRESSIONS",
        "LOCAL_PURE_PYTHON_COMPRESSIONS",
        "CogRangeRecord",
        "CogTransferLedger",
        "CogSupportDisposition",
        "CogMetadata",
        "HonuaCogError",
        "HonuaCogUnsupportedError",
        "HonuaWcsExceptionError",
    ):
        assert internal_or_detail not in top_exports

    assert SERVER_SUPPORTED_COMPRESSIONS == SUPPORTED_COMPRESSIONS
    assert LOCAL_PURE_PYTHON_COMPRESSIONS == ("NONE", "DEFLATE")
    assert set(LOCAL_OPTIONAL_CODEC_COMPRESSIONS) == {"LZW", "ZSTD", "JPEG", "WEBP"}
    assert "HonuaCogError" in honua_sdk.cog.__all__
    assert "SERVER_SUPPORTED_COMPRESSIONS" in honua_sdk.cog.__all__
    assert "LOCAL_PURE_PYTHON_COMPRESSIONS" in honua_sdk.cog.__all__
    assert "HonuaWcsExceptionError" in coverages_mod.__all__
    assert "HonuaRasterBudgetError" in coverages_mod.__all__


def test_predictor3_float32_multiband_and_float64_decode_exact_values() -> None:
    f32_vals = [1.25, -2.5, 3.75, 4.0, 10.5, -0.125, 42.0, 100.25, 0.0, 1.0, 2.0, 3.0, -5.5, 6.5, 7.5, 8.5]
    meta_f32 = _make_meta("DEFLATE", "float32", band_count=2, predictor=3)
    raw_f32 = _encode_fp_predictor3(f32_vals, meta_f32, "f")
    decoded_f32 = decode_tile_bytes(zlib.compress(raw_f32), meta_f32, (4, 2))
    assert list(struct.unpack("<16f", decoded_f32)) == pytest.approx(f32_vals)

    f64_vals = [1.125, 2.25, -3.5, 4.75, 5.0, 6.5, -7.25, 8.875]
    meta_f64 = _make_meta("NONE", "float64", band_count=1, predictor=3)
    raw_f64 = _encode_fp_predictor3(f64_vals, meta_f64, "d")
    decoded_f64 = decode_tile_bytes(raw_f64, meta_f64, (4, 2))
    assert list(struct.unpack("<8d", decoded_f64)) == pytest.approx(f64_vals)

    meta_bad = _make_meta("NONE", "uint8", predictor=4)
    with pytest.raises(HonuaCogError) as err:
        decode_tile_bytes(b"\x00" * 8, meta_bad, (4, 2))
    assert err.value.code == "unsupported-format"


def test_optional_codec_missing_gives_actionable_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    hide_libraries(monkeypatch, *DECODER_LIBRARIES)
    for comp in ("LZW", "ZSTD", "JPEG", "WEBP"):
        meta = _make_meta(compression=comp, pixel_type="uint8", bits_per_sample=8, band_count=1, predictor=1)
        with pytest.raises(HonuaCogError, match=r'honua-sdk\[raster\]') as err:
            decode_tile_bytes(b"fake-compressed", meta, (4, 2))
        assert err.value.code == "unsupported-format"


def test_deflate_truncated_and_big_endian_cog_tiles_rejected() -> None:
    meta = _make_meta("DEFLATE", "uint8")
    truncated = zlib.compress(bytes(range(8)))[:-4]
    with pytest.raises(HonuaCogError) as trunc_err:
        decode_tile_bytes(truncated, meta, (4, 2))
    assert trunc_err.value.code == "decoder-failed"

    be_meta = _make_meta("NONE", "uint8", byte_order=">")
    with pytest.raises(HonuaCogError) as be_err:
        decode_tile_bytes(bytes(8), be_meta, (4, 2))
    assert be_err.value.code == "unsupported-format"


def _gradient_tile() -> Any:
    numpy = pytest.importorskip("numpy")
    rows, cols = numpy.mgrid[0:32, 0:64]
    return numpy.stack([rows * 7, cols * 3, rows + cols], axis=-1).astype("uint8")


def _lossless_payload(comp: str, tile: Any) -> bytes:
    if comp == "ZSTD":
        return bytes(pytest.importorskip("zstandard").ZstdCompressor().compress(tile.tobytes()))
    if comp == "LZW":
        return _tiff_tile_payload(tile, compress="LZW")
    return _image_payload(tile, "WEBP", lossless=True)


def _tiff_tile_payload(tile: Any, **profile: Any) -> bytes:
    """Return the compressed bytes of the single strip a GeoTIFF writer produces for *tile*."""
    rasterio_io = pytest.importorskip("rasterio.io")
    height, width, bands = tile.shape
    with rasterio_io.MemoryFile() as file:
        with file.open(
            driver="GTiff", width=width, height=height, count=bands, dtype=tile.dtype, blockysize=height,
            interleave="pixel", **profile
        ) as dataset:
            dataset.write(tile.transpose(2, 0, 1))
        with file.open() as dataset:
            offset, size = (int(dataset.get_tag_item(f"BLOCK_{item}_0_0", "TIFF", bidx=1)) for item in ("OFFSET", "SIZE"))
        return bytes(file.getbuffer()[offset : offset + size])


def _image_payload(tile: Any, image_format: str, **options: Any) -> bytes:
    image = pytest.importorskip("PIL.Image")
    stream = io.BytesIO()
    image.fromarray(tile).save(stream, format=image_format, **options)
    return stream.getvalue()


def _rgb_meta(comp: str) -> CogMetadata:
    return _make_meta(comp, "uint8", band_count=3, photometric=2)


@pytest.mark.parametrize(
    ("comp", "library"),
    [
        ("ZSTD", "zstandard"),
        ("ZSTD", "imagecodecs"),
        ("ZSTD", "rasterio"),
        ("LZW", "imagecodecs"),
        ("LZW", "rasterio"),
        ("WEBP", "imagecodecs"),
        ("WEBP", "PIL"),
        ("WEBP", "rasterio"),
    ],
)
def test_lossless_tiles_decode_to_the_written_pixels(monkeypatch: pytest.MonkeyPatch, comp: str, library: str) -> None:
    tile = _gradient_tile()
    payload = _lossless_payload(comp, tile)
    use_only_decoder(monkeypatch, library)
    assert decode_tile_bytes(payload, _rgb_meta(comp), (64, 32)) == tile.tobytes()


@pytest.mark.parametrize("library", ["imagecodecs", "PIL", "rasterio"])
@pytest.mark.parametrize("image_format", ["JPEG", "WEBP"])
def test_lossy_tiles_decode_close_to_the_written_pixels(
    monkeypatch: pytest.MonkeyPatch, image_format: str, library: str
) -> None:
    numpy = pytest.importorskip("numpy")
    tile = _gradient_tile()
    options: dict[str, Any] = {"quality": 95, "subsampling": 0} if image_format == "JPEG" else {"quality": 95}
    payload = _image_payload(tile, image_format, **options)
    meta = _make_meta(image_format, "uint8", band_count=3, photometric=6 if image_format == "JPEG" else 2)
    use_only_decoder(monkeypatch, library)
    decoded = numpy.frombuffer(decode_tile_bytes(payload, meta, (64, 32)), "uint8").reshape(tile.shape)
    assert numpy.abs(decoded.astype(int) - tile).mean() < 6


def test_extended_webp_tiles_decode(monkeypatch: pytest.MonkeyPatch) -> None:
    tile = _gradient_tile()
    payload = _image_payload(tile, "WEBP", lossless=True, exif=b"Exif\0\0II*\0\x08\0\0\0\0\0")
    assert payload[12:16] == b"VP8X"
    use_only_decoder(monkeypatch, "imagecodecs")
    assert decode_tile_bytes(payload, _rgb_meta("WEBP"), (64, 32)) == tile.tobytes()


@pytest.mark.parametrize(
    ("comp", "library"),
    [
        ("ZSTD", "zstandard"),
        ("ZSTD", "imagecodecs"),
        ("LZW", "imagecodecs"),
        ("WEBP", "imagecodecs"),
        ("WEBP", "PIL"),
        ("JPEG", "imagecodecs"),
        ("JPEG", "PIL"),
    ],
)
def test_a_tile_larger_than_declared_is_refused(monkeypatch: pytest.MonkeyPatch, comp: str, library: str) -> None:
    tile = _gradient_tile()
    payload = _image_payload(tile, "JPEG") if comp == "JPEG" else _lossless_payload(comp, tile)
    use_only_decoder(monkeypatch, library)
    with pytest.raises(HonuaCogError) as error:
        decode_tile_bytes(payload, _rgb_meta(comp), (32, 32))
    assert error.value.code == "byte-limit-exceeded"


@pytest.mark.parametrize("library", ["zstandard", "imagecodecs", "PIL", "rasterio"])
@pytest.mark.parametrize("comp", ["ZSTD", "LZW", "JPEG", "WEBP"])
def test_a_corrupt_tile_is_an_error(monkeypatch: pytest.MonkeyPatch, comp: str, library: str) -> None:
    supported = {"zstandard": {"ZSTD"}, "PIL": {"JPEG", "WEBP"}}.get(library, set(LOCAL_OPTIONAL_CODEC_COMPRESSIONS))
    use_only_decoder(monkeypatch, library)
    with pytest.raises(HonuaCogError) as error:
        decode_tile_bytes(b"not a compressed tile", _rgb_meta(comp), (64, 32))
    assert error.value.code == ("decoder-failed" if comp in supported else "unsupported-format")


def test_a_decoder_that_cannot_bound_its_output_is_refused() -> None:
    def ignores_the_bound(_compressed: bytes) -> bytes:
        raise AssertionError("must not run without an output buffer")

    def returns_nothing(_compressed: bytes, *, out: bytearray) -> None:
        assert len(out) == 9

    for decoder in (ignores_the_bound, returns_nothing):
        with pytest.raises(HonuaCogError) as error:
            _call_bounded_imagecodecs_bytes(decoder, b"tile", (8, "LZW"))
        assert error.value.code == "unsupported-format"


def test_tile_wrapper_is_a_little_endian_tiff_around_the_payload() -> None:
    meta = _make_meta("LZW", "uint8")
    spec = TileDecodeSpec(metadata=meta, tile_width=4, tile_height=2, expected_bytes=8)
    wrapped = _build_single_strip_tiff(b"lzw-bytes", "LZW", spec)
    header = parse_tiff_header(wrapped)
    assert (header.byte_order, header.is_bigtiff, header.first_ifd_offset) == ("<", False, 8)
    assert wrapped.endswith(b"lzw-bytes")


@pytest.mark.parametrize("library", ["imagecodecs", "rasterio"])
def test_a_compressed_mask_of_a_color_image_decodes_to_single_bits(
    monkeypatch: pytest.MonkeyPatch, library: str
) -> None:
    numpy = pytest.importorskip("numpy")
    bits = numpy.packbits(numpy.arange(20 * 16).reshape(16, 20) % 3 == 0, axis=1).tobytes()
    compressed = pytest.importorskip("imagecodecs").lzw_encode(bits)
    mask = CogMask(20, 16, (0,), (len(compressed),), "LZW", bits_per_sample=1)
    use_only_decoder(monkeypatch, library)
    assert decode_mask_tile(compressed, _rgb_meta("JPEG"), mask) == bits
