"""Bounded COG tile decompression (pure-Python + optional ``honua-sdk[raster]`` codecs)."""

from __future__ import annotations

import importlib
import io
import struct
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ._cog_models import (
    LOCAL_OPTIONAL_CODEC_COMPRESSIONS,
    LOCAL_PURE_PYTHON_COMPRESSIONS,
    CogMetadata,
)
from ._masked_printing import print_without_credentials
from .errors import HonuaCogError

_FLOAT_BYTE_WIDTHS: Mapping[str, int] = {"float32": 4, "float64": 8}
_TIFF_COMP_CODES: Mapping[str, int] = {"LZW": 5, "JPEG": 7, "ZSTD": 50000, "WEBP": 50001}
_SAMPLE_FORMAT_CODES: Mapping[str, int] = {
    "uint8": 1,
    "uint16": 1,
    "uint32": 1,
    "int8": 2,
    "int16": 2,
    "int32": 2,
    "float32": 3,
    "float64": 3,
}
_DECODER_ERRORS = (OSError, ValueError, RuntimeError, TypeError, OverflowError)
_TAG_STRIP_OFFSETS = 273
_TIFF_SHORT = 3
_TIFF_INLINE_BYTES = 4
_NDIM_3D = 3
_JPEG_SOF_MARKERS = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})
_JPEG_STANDALONE_MARKERS = frozenset({0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8})
_JPEG_MIN_SOF_LEN = 7
_JPEG_END_MARKERS = frozenset({0xD9, 0xDA})
_WEBP_HEADER_MIN = 20
_WEBP_VP8X_MIN = 30
_WEBP_VP8_MIN = 30
_WEBP_VP8L_MIN = 25
_WEBP_VP8_MAGIC = b"\x9d\x01\x2a"
_WEBP_VP8L_SIG = 0x2F
_JPEG_MARKER_PREFIX = 0xFF
_JPEG_START = b"\xff\xd8"
_JPEG_END = b"\xff\xd9"
#: An Adobe segment up to its last byte, which says whether three components are RGB (0) or YCbCr (1).
_JPEG_COLOR_SEGMENT = b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00"
_JPEG_COLOR_TRANSFORMS: Mapping[int, int] = {2: 0, 6: 1}
_RGB_BAND_COUNT = 3
_MIN_SEG_LEN = 2


@print_without_credentials
@dataclass(frozen=True, slots=True)
class TileDecodeSpec:
    """Bounded decoding parameters for a single COG tile."""

    metadata: CogMetadata
    tile_width: int
    tile_height: int
    expected_bytes: int


def _try_import(module_name: str) -> Any | None:
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


def _decompress_deflate_bounded(compressed: bytes, max_bytes: int) -> bytes:
    try:
        decompressor = zlib.decompressobj()
        raw = decompressor.decompress(compressed, max_length=max_bytes + 1)
        if len(raw) <= max_bytes:
            raw += decompressor.flush(max_bytes + 1 - len(raw))
    except zlib.error as exc:
        raise HonuaCogError("decoder-failed", f"Failed to decompress DEFLATE COG tile: {exc}") from exc
    if len(raw) > max_bytes or decompressor.unconsumed_tail:
        raise HonuaCogError(
            "byte-limit-exceeded",
            f"Decompressed COG tile exceeds expected tile buffer ({max_bytes} bytes).",
        )
    if not decompressor.eof:
        raise HonuaCogError("decoder-failed", "Truncated DEFLATE COG tile stream.")
    return raw


def _check_decoded_size(raw: bytes, max_bytes: int, comp: str) -> bytes:
    if len(raw) > max_bytes:
        raise HonuaCogError(
            "byte-limit-exceeded",
            f"Decompressed {comp} COG tile ({len(raw)} bytes) exceeds expected tile buffer ({max_bytes} bytes).",
        )
    return raw


def _call_bounded_imagecodecs_bytes(fn: Any, compressed: bytes, bound: tuple[int, str]) -> bytes:
    max_bytes, comp = bound
    out_buf = bytearray(max_bytes + 1)
    try:
        decoded = fn(compressed, out=out_buf)
    except TypeError as exc:
        raise HonuaCogError(
            "unsupported-format",
            f"Optional {comp} decoder cannot enforce bounded output size ({max_bytes} bytes).",
        ) from exc
    except _DECODER_ERRORS as exc:
        detail = str(exc).lower()
        if "small" in detail or "overflow" in detail or "buffer" in detail:
            raise HonuaCogError(
                "byte-limit-exceeded",
                f"Decompressed {comp} COG tile exceeds expected tile buffer ({max_bytes} bytes).",
            ) from exc
        raise HonuaCogError("decoder-failed", f"Failed to decompress {comp} COG tile: {exc}") from exc
    if decoded is None:
        raise HonuaCogError(
            "unsupported-format",
            f"Optional {comp} decoder returned no bounded output slice.",
        )
    return _check_decoded_size(bytes(decoded), max_bytes, comp)


def _next_jpeg_marker(data: bytes, pos: int) -> tuple[int, int] | None:
    end = len(data)
    while pos < end and data[pos] != _JPEG_MARKER_PREFIX:
        pos += 1
    while pos < end and data[pos] == _JPEG_MARKER_PREFIX:
        pos += 1
    if pos >= end:
        return None
    return data[pos], pos + 1


def complete_jpeg_tile(tile: bytes, tables: bytes, metadata: CogMetadata) -> bytes:
    """Return a JPEG tile as an image of its own, with the tables and colour space that its TIFF directory holds."""
    if not tile.startswith(_JPEG_START):
        return tile
    segments = tables.removeprefix(_JPEG_START).removesuffix(_JPEG_END)
    transform = _JPEG_COLOR_TRANSFORMS.get(metadata.photometric)
    if metadata.band_count == _RGB_BAND_COUNT and transform is not None:
        segments = _JPEG_COLOR_SEGMENT + bytes([transform]) + segments
    return _JPEG_START + segments + tile.removeprefix(_JPEG_START)


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    if len(data) < _MIN_SEG_LEN or data[:2] != b"\xff\xd8":
        return None
    pos = 2
    end = len(data)
    while pos + 1 < end:
        found = _next_jpeg_marker(data, pos)
        if found is None:
            break
        marker, pos = found
        if marker in _JPEG_END_MARKERS:
            break
        if marker in _JPEG_STANDALONE_MARKERS:
            continue
        if pos + 2 > end:
            break
        seg_len = struct.unpack_from(">H", data, pos)[0]
        if seg_len < _MIN_SEG_LEN or pos + seg_len > end:
            break
        if marker in _JPEG_SOF_MARKERS and seg_len >= _JPEG_MIN_SOF_LEN:
            height, width = struct.unpack_from(">HH", data, pos + 3)
            return (int(width), int(height))
        pos += seg_len
    return None


def _parse_webp_dimensions(data: bytes) -> tuple[int, int] | None:
    if len(data) < _WEBP_HEADER_MIN or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    fourcc = data[12:16]
    if fourcc == b"VP8X" and len(data) >= _WEBP_VP8X_MIN:
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        return (width, height)
    if fourcc == b"VP8 " and len(data) >= _WEBP_VP8_MIN and data[23:26] == _WEBP_VP8_MAGIC:
        raw_w, raw_h = struct.unpack_from("<HH", data, 26)
        return (int(raw_w & 0x3FFF), int(raw_h & 0x3FFF))
    if fourcc == b"VP8L" and len(data) >= _WEBP_VP8L_MIN and data[20] == _WEBP_VP8L_SIG:
        bits = struct.unpack_from("<I", data, 21)[0]
        return (int((bits & 0x3FFF) + 1), int(((bits >> 14) & 0x3FFF) + 1))
    return None


def _validate_image_header(compressed: bytes, comp: str, spec: TileDecodeSpec) -> None:
    dims = _parse_jpeg_dimensions(compressed) if comp == "JPEG" else _parse_webp_dimensions(compressed)
    if dims is None:
        raise HonuaCogError("decoder-failed", f"Invalid or truncated {comp} COG tile header.")
    width, height = dims
    if width <= 0 or height <= 0 or width * height > spec.tile_width * spec.tile_height:
        raise HonuaCogError(
            "byte-limit-exceeded",
            f"Decoded {comp} tile dimensions ({width}x{height}) exceed "
            f"tile shape ({spec.tile_width}x{spec.tile_height}).",
        )


def _decode_zstd_optional(compressed: bytes, max_bytes: int) -> bytes | None:
    zstd = _try_import("zstandard")
    if zstd is not None:
        zstd_err = getattr(zstd, "ZstdError", ValueError)
        try:
            with zstd.ZstdDecompressor().stream_reader(io.BytesIO(compressed)) as reader:
                raw = reader.read(max_bytes + 1)
        except (*_DECODER_ERRORS, zstd_err) as exc:
            raise HonuaCogError("decoder-failed", f"Failed to decompress ZSTD COG tile: {exc}") from exc
        return _check_decoded_size(bytes(raw), max_bytes, "ZSTD")

    imagecodecs = _try_import("imagecodecs")
    if imagecodecs is not None and hasattr(imagecodecs, "zstd_decode"):
        return _call_bounded_imagecodecs_bytes(imagecodecs.zstd_decode, compressed, (max_bytes, "ZSTD"))
    return None


def _decode_lzw_optional(compressed: bytes, max_bytes: int) -> bytes | None:
    imagecodecs = _try_import("imagecodecs")
    if imagecodecs is None:
        return None
    fn = getattr(imagecodecs, "tiff_lzw_decode", None) or getattr(imagecodecs, "lzw_decode", None)
    if fn is None:
        return None
    return _call_bounded_imagecodecs_bytes(fn, compressed, (max_bytes, "LZW"))


def _decode_image_optional(compressed: bytes, comp: str, spec: TileDecodeSpec) -> bytes | None:
    imagecodecs = _try_import("imagecodecs")
    fn_name = "jpeg_decode" if comp == "JPEG" else "webp_decode"
    if imagecodecs is not None and hasattr(imagecodecs, fn_name):
        _validate_image_header(compressed, comp, spec)
        try:
            arr = getattr(imagecodecs, fn_name)(compressed)
            raw = arr.tobytes() if hasattr(arr, "tobytes") else bytes(arr)
        except _DECODER_ERRORS as exc:
            raise HonuaCogError("decoder-failed", f"Failed to decode {comp} COG tile: {exc}") from exc
        return _check_decoded_size(raw, spec.expected_bytes, comp)

    pil_image = _try_import("PIL.Image")
    if pil_image is None:
        return None
    try:
        with pil_image.open(io.BytesIO(compressed)) as img:
            if img.width * img.height > spec.tile_width * spec.tile_height:
                raise HonuaCogError(
                    "byte-limit-exceeded",
                    f"Decoded {comp} tile dimensions ({img.width}x{img.height}) exceed "
                    f"tile shape ({spec.tile_width}x{spec.tile_height}).",
                )
            raw = img.tobytes()
    except HonuaCogError:
        raise
    except _DECODER_ERRORS as exc:
        raise HonuaCogError("decoder-failed", f"Failed to decode {comp} COG tile: {exc}") from exc
    return _check_decoded_size(raw, spec.expected_bytes, comp)


def _build_single_strip_tiff(compressed: bytes, comp: str, spec: TileDecodeSpec) -> bytes:
    """Wrap one compressed tile payload in a minimal little-endian single-strip TIFF."""
    meta = spec.metadata
    bands = meta.band_count
    comp_code = _TIFF_COMP_CODES[comp]
    sample_fmt = _SAMPLE_FORMAT_CODES.get(meta.pixel_type, 1)
    entries: list[tuple[int, int, int, int | bytes]] = [
        (256, 4, 1, spec.tile_width),
        (257, 4, 1, spec.tile_height),
        (258, 3, bands, struct.pack(f"<{bands}H", *([meta.bits_per_sample] * bands))),
        (259, 3, 1, comp_code),
        (262, 3, 1, meta.photometric),
        (273, 4, 1, 0),
        (277, 3, 1, bands),
        (278, 4, 1, spec.tile_height),
        (279, 4, 1, len(compressed)),
        (284, 3, 1, 1),
        (339, 3, bands, struct.pack(f"<{bands}H", *([sample_fmt] * bands))),
    ]
    ifd_offset = 8
    extra_offset = ifd_offset + 2 + len(entries) * 12 + 4
    extra_blobs = bytearray()
    packed_entries: list[bytes] = []
    strip_entry_idx = -1
    for idx, (tag, ftype, count, val) in enumerate(entries):
        if tag == _TAG_STRIP_OFFSETS:
            strip_entry_idx = idx
            packed_entries.append(b"")
            continue
        if isinstance(val, int):
            val_bytes = struct.pack("<H", val) + b"\x00\x00" if ftype == _TIFF_SHORT else struct.pack("<I", val)
        elif len(val) <= _TIFF_INLINE_BYTES:
            val_bytes = val.ljust(_TIFF_INLINE_BYTES, b"\x00")
        else:
            ptr = extra_offset + len(extra_blobs)
            extra_blobs.extend(val)
            val_bytes = struct.pack("<I", ptr)
        packed_entries.append(struct.pack("<HHI", tag, ftype, count) + val_bytes)
    strip_offset = extra_offset + len(extra_blobs)
    packed_entries[strip_entry_idx] = struct.pack("<HHII", _TAG_STRIP_OFFSETS, 4, 1, strip_offset)
    header = struct.pack("<2sHI", b"II", 42, ifd_offset)
    ifd = struct.pack("<H", len(entries)) + b"".join(packed_entries) + struct.pack("<I", 0)
    return header + ifd + bytes(extra_blobs) + compressed


def _decode_via_rasterio(compressed: bytes, comp: str, spec: TileDecodeSpec) -> bytes | None:
    rasterio_io = _try_import("rasterio.io")
    if rasterio_io is None:
        return None
    tiff_bytes = _build_single_strip_tiff(compressed, comp, spec)
    try:
        with rasterio_io.MemoryFile(tiff_bytes) as mem, mem.open(driver="GTiff") as ds:
            if ds.width != spec.tile_width or ds.height != spec.tile_height or ds.count != spec.metadata.band_count:
                raise HonuaCogError(
                    "byte-limit-exceeded",
                    f"Decoded {comp} tile shape ({ds.count}x{ds.height}x{ds.width}) does not match "
                    f"expected ({spec.metadata.band_count}x{spec.tile_height}x{spec.tile_width}).",
                )
            arr = ds.read()
            if spec.metadata.bits_per_sample == 1:
                arr = importlib.import_module("numpy").packbits(arr, axis=2)
            raw = arr.transpose(1, 2, 0).tobytes() if getattr(arr, "ndim", 0) == _NDIM_3D else arr.tobytes()
    except HonuaCogError:
        raise
    except _DECODER_ERRORS as exc:
        raise HonuaCogError("decoder-failed", f"Failed to decode {comp} COG tile via rasterio: {exc}") from exc
    return _check_decoded_size(raw, spec.expected_bytes, comp)


def _try_optional_codec(compressed: bytes, comp: str, spec: TileDecodeSpec) -> bytes | None:
    if comp == "ZSTD":
        decoded = _decode_zstd_optional(compressed, spec.expected_bytes)
    elif comp == "LZW":
        decoded = _decode_lzw_optional(compressed, spec.expected_bytes)
    elif comp in ("JPEG", "WEBP"):
        decoded = _decode_image_optional(compressed, comp, spec)
    else:
        return None
    return decoded if decoded is not None else _decode_via_rasterio(compressed, comp, spec)


def decompress_tile_payload(compressed: bytes, comp: str, spec: TileDecodeSpec) -> bytes:
    """Decompress one COG tile using pure Python or optional ``honua-sdk[raster]`` codecs."""
    if comp == "NONE":
        return bytes(compressed[: spec.expected_bytes])
    if comp == "DEFLATE":
        return _decompress_deflate_bounded(compressed, spec.expected_bytes)

    decoded = _try_optional_codec(compressed, comp, spec)
    if decoded is not None:
        return decoded

    pure_list = ", ".join(LOCAL_PURE_PYTHON_COMPRESSIONS)
    if comp in LOCAL_OPTIONAL_CODEC_COMPRESSIONS:
        raise HonuaCogError(
            "unsupported-format",
            f"Direct client-side COG tile decoding supports {pure_list} without optional dependencies; "
            f"got {comp!r}. Install optional raster codecs with `pip install \"honua-sdk[raster]\"` "
            "(or install imagecodecs/zstandard/Pillow), or use the managed server tile route "
            "`client.cog().tile(...)`.",
        )
    raise HonuaCogError(
        "unsupported-format",
        f"Unsupported COG tile compression {comp!r}. Pure-Python direct decode supports {pure_list}; "
        "optional `honua-sdk[raster]` adds LZW, ZSTD, JPEG, and WEBP.",
    )


def undo_floating_point_predictor(raw: bytearray, tile_width: int, metadata: CogMetadata) -> bytes:
    """Reverse TIFF Technical Note 3 floating-point horizontal differencing (Predictor=3)."""
    bps_bytes = _FLOAT_BYTE_WIDTHS.get(metadata.pixel_type)
    if bps_bytes is None:
        raise HonuaCogError(
            "unsupported-format",
            f"Floating-point predictor (3) requires float32 or float64 pixels; got {metadata.pixel_type!r}.",
        )
    row_samples = tile_width * metadata.band_count
    row_bytes = row_samples * bps_bytes
    stride = metadata.band_count
    out = bytearray(len(raw))
    for row_start in range(0, len(raw), row_bytes):
        row = bytearray(raw[row_start : row_start + row_bytes])
        if len(row) < row_bytes:
            break
        for idx in range(stride, row_bytes):
            row[idx] = (row[idx] + row[idx - stride]) & 0xFF
        for sample_idx in range(row_samples):
            dst_base = row_start + sample_idx * bps_bytes
            for byte_plane in range(bps_bytes):
                out[dst_base + (bps_bytes - 1 - byte_plane)] = row[byte_plane * row_samples + sample_idx]
    return bytes(out)
