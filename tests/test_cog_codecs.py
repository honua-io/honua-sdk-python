"""Tests for lean top-level namespace and real-world COG codec / Predictor=3 support."""

from __future__ import annotations

import builtins
import io
import struct
import types
import zlib
from typing import Any

import pytest

import honua_sdk
from honua_sdk._cog_codecs import TileDecodeSpec, _build_single_strip_tiff
from honua_sdk._cog_tiff import parse_tiff_header
from honua_sdk._cog_window import decode_tile_bytes
from honua_sdk.cog import (
    LOCAL_OPTIONAL_CODEC_COMPRESSIONS,
    LOCAL_PURE_PYTHON_COMPRESSIONS,
    SERVER_SUPPORTED_COMPRESSIONS,
    SUPPORTED_COMPRESSIONS,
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
    blocked = {"zstandard", "imagecodecs", "PIL", "PIL.Image", "rasterio", "rasterio.io"}
    real_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name in blocked or name.split(".", 1)[0] in blocked:
            raise ImportError(f"blocked {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    for comp in ("LZW", "ZSTD", "JPEG", "WEBP"):
        meta = _make_meta(compression=comp, pixel_type="uint8", bits_per_sample=8, band_count=1, predictor=1)
        with pytest.raises(HonuaCogError, match=r'honua-sdk\[raster\]') as err:
            decode_tile_bytes(b"fake-compressed", meta, (4, 2))
        assert err.value.code == "unsupported-format"


def _mini_jpeg(width: int, height: int) -> bytes:
    sof0 = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8\xff\xc0" + struct.pack(">H", len(sof0) + 2) + sof0 + b"\xff\xd9"


def _mini_webp_vp8l(width: int, height: int) -> bytes:
    bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    vp8l = b"\x2f" + struct.pack("<I", bits)
    return b"RIFF" + struct.pack("<I", 4 + 8 + len(vp8l)) + b"WEBP" + b"VP8L" + struct.pack("<I", len(vp8l)) + vp8l


def test_optional_zstd_lzw_jpeg_webp_and_rasterio_delegation(monkeypatch: pytest.MonkeyPatch) -> None:
    expected_payload = bytes(range(1, 9))

    class _FakeZstdDecompressor:
        def stream_reader(self, stream: io.BytesIO) -> io.BytesIO:
            data = stream.read()
            return io.BytesIO(b"\x00" * 100 if data == b"bomb" else expected_payload)

    def _lzw(_b: bytes, *, out: bytearray | None = None) -> bytes:
        assert out is not None and len(out) == 9
        return expected_payload

    fake_zstd = types.SimpleNamespace(ZstdDecompressor=_FakeZstdDecompressor, ZstdError=ValueError)
    fake_ic = types.SimpleNamespace(
        tiff_lzw_decode=_lzw,
        jpeg_decode=lambda _b: expected_payload,
        webp_decode=lambda _b: expected_payload,
    )

    def _fake_try_import(name: str) -> Any | None:
        return {"zstandard": fake_zstd, "imagecodecs": fake_ic}.get(name)

    monkeypatch.setattr("honua_sdk._cog_codecs._try_import", _fake_try_import)
    payloads = {"ZSTD": b"ok", "LZW": b"ok", "JPEG": _mini_jpeg(4, 2), "WEBP": _mini_webp_vp8l(4, 2)}
    for comp, raw in payloads.items():
        meta = _make_meta(compression=comp, pixel_type="uint8", bits_per_sample=8, band_count=1, predictor=1)
        assert decode_tile_bytes(raw, meta, (4, 2)) == expected_payload

    zstd_meta = _make_meta(compression="ZSTD", pixel_type="uint8", bits_per_sample=8, band_count=1, predictor=1)
    with pytest.raises(HonuaCogError) as bomb_err:
        decode_tile_bytes(b"bomb", zstd_meta, (4, 2))
    assert bomb_err.value.code == "byte-limit-exceeded"


def test_imagecodecs_bounded_zstd_lzw_and_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_out_lens: list[int] = []

    def _bounded(_b: bytes, *, out: bytearray) -> bytes:
        seen_out_lens.append(len(out))
        return bytes(range(8))

    fake_ic = types.SimpleNamespace(zstd_decode=_bounded, tiff_lzw_decode=lambda _b: b"unbounded")
    monkeypatch.setattr("honua_sdk._cog_codecs._try_import", lambda n: fake_ic if n == "imagecodecs" else None)

    zstd_meta = _make_meta("ZSTD", "uint8")
    assert decode_tile_bytes(b"z", zstd_meta, (4, 2)) == bytes(range(8))
    assert seen_out_lens == [9]

    lzw_meta = _make_meta("LZW", "uint8")
    with pytest.raises(HonuaCogError) as err:
        decode_tile_bytes(b"lzw", lzw_meta, (4, 2))
    assert err.value.code == "unsupported-format"

    none_ic = types.SimpleNamespace(zstd_decode=lambda _b, *, out: None)
    monkeypatch.setattr("honua_sdk._cog_codecs._try_import", lambda n: none_ic if n == "imagecodecs" else None)
    with pytest.raises(HonuaCogError) as none_err:
        decode_tile_bytes(b"z", zstd_meta, (4, 2))
    assert none_err.value.code == "unsupported-format"


def test_imagecodecs_jpeg_webp_header_validation_blocks_before_decode(monkeypatch: pytest.MonkeyPatch) -> None:
    def _must_not_run(_b: bytes) -> bytes:
        raise AssertionError("pixel decoder must not run on invalid or oversized header")

    fake_ic = types.SimpleNamespace(jpeg_decode=_must_not_run, webp_decode=_must_not_run)
    monkeypatch.setattr("honua_sdk._cog_codecs._try_import", lambda n: fake_ic if n == "imagecodecs" else None)

    jpeg_meta = _make_meta("JPEG", "uint8")
    webp_meta = _make_meta("WEBP", "uint8")
    with pytest.raises(HonuaCogError) as big_jpg:
        decode_tile_bytes(_mini_jpeg(64, 64), jpeg_meta, (4, 2))
    assert big_jpg.value.code == "byte-limit-exceeded"
    with pytest.raises(HonuaCogError) as bad_jpg:
        decode_tile_bytes(b"not-a-jpeg", jpeg_meta, (4, 2))
    assert bad_jpg.value.code == "decoder-failed"
    with pytest.raises(HonuaCogError) as big_webp:
        decode_tile_bytes(_mini_webp_vp8l(64, 64), webp_meta, (4, 2))
    assert big_webp.value.code == "byte-limit-exceeded"
    with pytest.raises(HonuaCogError) as bad_webp:
        decode_tile_bytes(b"not-a-webp", webp_meta, (4, 2))
    assert bad_webp.value.code == "decoder-failed"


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


def test_imagecodecs_overflow_error_and_webp_vp8_vp8x_and_jpeg_app0(monkeypatch: pytest.MonkeyPatch) -> None:
    def _overflow(_b: bytes, *, out: bytearray) -> bytes:
        raise ValueError("destination buffer too small")

    def _corrupt(_b: bytes, *, out: bytearray) -> bytes:
        raise RuntimeError("corrupt frame")

    fake_ic = types.SimpleNamespace(
        zstd_decode=_overflow,
        tiff_lzw_decode=_corrupt,
        jpeg_decode=lambda _b: bytes(8),
        webp_decode=lambda _b: bytes(8),
    )
    monkeypatch.setattr("honua_sdk._cog_codecs._try_import", lambda n: fake_ic if n == "imagecodecs" else None)

    with pytest.raises(HonuaCogError) as ov:
        decode_tile_bytes(b"z", _make_meta("ZSTD", "uint8"), (4, 2))
    assert ov.value.code == "byte-limit-exceeded"
    with pytest.raises(HonuaCogError) as cor:
        decode_tile_bytes(b"l", _make_meta("LZW", "uint8"), (4, 2))
    assert cor.value.code == "decoder-failed"

    app0 = b"\xff\xe0\x00\x04\x00\x00"
    jpg_with_app0 = b"\xff\xd8" + app0 + _mini_jpeg(4, 2)[2:]
    assert decode_tile_bytes(jpg_with_app0, _make_meta("JPEG", "uint8"), (4, 2)) == bytes(8)

    vp8x_payload = b"\x00" * 4 + (3).to_bytes(3, "little") + (1).to_bytes(3, "little")
    vp8x = b"RIFF" + struct.pack("<I", 4 + 8 + len(vp8x_payload)) + b"WEBP" + b"VP8X" + struct.pack("<I", len(vp8x_payload)) + vp8x_payload
    assert decode_tile_bytes(vp8x, _make_meta("WEBP", "uint8"), (4, 2)) == bytes(8)

    vp8_payload = b"\x00\x00\x00\x9d\x01\x2a" + struct.pack("<HH", 4, 2)
    vp8 = b"RIFF" + struct.pack("<I", 4 + 8 + len(vp8_payload)) + b"WEBP" + b"VP8 " + struct.pack("<I", len(vp8_payload)) + vp8_payload
    assert decode_tile_bytes(vp8, _make_meta("WEBP", "uint8"), (4, 2)) == bytes(8)


def test_optional_pil_image_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    expected_payload = bytes(range(10, 18))

    class _FakeImg:
        def __init__(self, w: int, h: int) -> None:
            self.width, self.height = w, h

        def __enter__(self) -> "_FakeImg":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def tobytes(self) -> bytes:
            return expected_payload

    fake_pil = types.SimpleNamespace(open=lambda s: _FakeImg(99, 99) if s.read() == b"huge" else _FakeImg(4, 2))
    monkeypatch.setattr("honua_sdk._cog_codecs._try_import", lambda n: fake_pil if n == "PIL.Image" else None)

    webp_meta = _make_meta("WEBP", "uint8")
    assert decode_tile_bytes(b"ok", webp_meta, (4, 2)) == expected_payload
    with pytest.raises(HonuaCogError) as huge_err:
        decode_tile_bytes(b"huge", webp_meta, (4, 2))
    assert huge_err.value.code == "byte-limit-exceeded"


def test_optional_rasterio_memoryfile_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    expected_payload = bytes(range(10, 18))
    captured_tiff: list[bytes] = []

    class _FakeArray:
        ndim = 3

        def transpose(self, *axes: int) -> "_FakeArray":
            assert axes == (1, 2, 0)
            return self

        def tobytes(self) -> bytes:
            return expected_payload

    class _FakeDataset:
        width, height, count = 4, 2, 1

        def __enter__(self) -> "_FakeDataset":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> _FakeArray:
            return _FakeArray()

    class _FakeMemFile:
        def __init__(self, data: bytes) -> None:
            captured_tiff.append(data)

        def __enter__(self) -> "_FakeMemFile":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def open(self) -> _FakeDataset:
            return _FakeDataset()

    fake_rio_io = types.SimpleNamespace(MemoryFile=_FakeMemFile)
    monkeypatch.setattr("honua_sdk._cog_codecs._try_import", lambda n: fake_rio_io if n == "rasterio.io" else None)

    lzw_meta = _make_meta("LZW", "uint8")
    assert decode_tile_bytes(b"lzw-bytes", lzw_meta, (4, 2)) == expected_payload
    assert len(captured_tiff) == 1
    header = parse_tiff_header(captured_tiff[0])
    assert (header.byte_order, header.is_bigtiff, header.first_ifd_offset) == ("<", False, 8)
    spec = TileDecodeSpec(metadata=lzw_meta, tile_width=4, tile_height=2, expected_bytes=8)
    assert _build_single_strip_tiff(b"lzw-bytes", "LZW", spec) == captured_tiff[0]
