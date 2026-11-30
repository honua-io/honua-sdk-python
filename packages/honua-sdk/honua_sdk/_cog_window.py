"""COG overview selection, tile decompression, and bounded spatial window assembly."""

from __future__ import annotations

import math
import struct
import zlib
from collections.abc import Mapping
from dataclasses import dataclass

from ._cog_models import CogMetadata, CogOverviewLevel
from .errors import HonuaCogError

_HORIZONTAL_PREDICTOR = 2
_CHUNKY_PLANAR_CONFIG = 1
_UINT16_BYTES = 2
_UINT32_BYTES = 4

_PIXEL_BYTE_WIDTH: Mapping[str, int] = {
    "uint8": 1,
    "int8": 1,
    "uint16": 2,
    "int16": 2,
    "uint32": 4,
    "int32": 4,
    "float32": 4,
    "float64": 8,
}


@dataclass(frozen=True, slots=True)
class TileSliceTarget:
    """One tile byte range required for a bounded window read."""

    tile_col: int
    tile_row: int
    offset: int
    length: int


@dataclass(frozen=True, slots=True)
class WindowPlan:
    """Resolved overview level, tile byte ranges, and pixel mapping for a window read."""

    overview: CogOverviewLevel
    bbox: tuple[float, float, float, float]
    output_size: tuple[int, int]
    geo_transform: tuple[float, float, float, float, float, float]
    src_col_bounds: tuple[float, float]
    src_row_bounds: tuple[float, float]
    tiles: tuple[TileSliceTarget, ...]


def _select_overview(
    metadata: CogMetadata,
    bbox: tuple[float, float, float, float],
    output_size: tuple[int, int],
) -> tuple[CogOverviewLevel, tuple[float, float, float, float, float, float]]:
    if metadata.geo_transform is None or not metadata.overviews:
        raise HonuaCogError("unsupported-extent", "COG lacks georeferencing or tiled overviews.")
    ox, px, rot_x, oy, rot_y, py = metadata.geo_transform
    if rot_x != 0.0 or rot_y != 0.0 or px == 0.0 or py == 0.0:
        raise HonuaCogError("unsupported-extent", "Rotated or degenerate COG geotransforms are not supported.")
    target_px_x = (bbox[2] - bbox[0]) / output_size[0]
    target_px_y = (bbox[3] - bbox[1]) / output_size[1]
    chosen = metadata.overviews[0]
    chosen_gt = metadata.geo_transform
    for level in metadata.overviews[1:]:
        if level.width <= 0 or level.height <= 0:
            continue
        scale_x = metadata.width / level.width
        scale_y = metadata.height / level.height
        if abs(px * scale_x) <= target_px_x and abs(py * scale_y) <= target_px_y:
            chosen = level
            chosen_gt = (ox, px * scale_x, 0.0, oy, 0.0, py * scale_y)
    return (chosen, chosen_gt)


def plan_window_read(
    metadata: CogMetadata,
    bbox: tuple[float, float, float, float],
    output_size: tuple[int, int],
) -> WindowPlan:
    """Compute the minimal set of COG tiles intersecting *bbox* at *output_size*."""
    overview, gt = _select_overview(metadata, bbox, output_size)
    ox, px, _, oy, _, py = gt
    col_a, col_b = (bbox[0] - ox) / px, (bbox[2] - ox) / px
    row_a, row_b = (bbox[3] - oy) / py, (bbox[1] - oy) / py
    col_min, col_max = min(col_a, col_b), max(col_a, col_b)
    row_min, row_max = min(row_a, row_b), max(row_a, row_b)

    tiles_across = math.ceil(overview.width / overview.tile_width)
    tiles_down = math.ceil(overview.height / overview.tile_height)
    tx_start = max(0, math.floor(col_min / overview.tile_width))
    tx_end = min(tiles_across - 1, math.floor(max(col_max - 1e-9, col_min) / overview.tile_width))
    ty_start = max(0, math.floor(row_min / overview.tile_height))
    ty_end = min(tiles_down - 1, math.floor(max(row_max - 1e-9, row_min) / overview.tile_height))

    targets: list[TileSliceTarget] = []
    for ty in range(ty_start, ty_end + 1):
        for tx in range(tx_start, tx_end + 1):
            tile_idx = ty * tiles_across + tx
            if tile_idx >= len(overview.tile_offsets) or tile_idx >= len(overview.tile_byte_counts):
                continue
            byte_len = overview.tile_byte_counts[tile_idx]
            if byte_len > 0:
                targets.append(
                    TileSliceTarget(tile_col=tx, tile_row=ty, offset=overview.tile_offsets[tile_idx], length=byte_len)
                )

    return WindowPlan(
        overview=overview,
        bbox=bbox,
        output_size=output_size,
        geo_transform=gt,
        src_col_bounds=(col_min, col_max),
        src_row_bounds=(row_min, row_max),
        tiles=tuple(targets),
    )


def _undo_horizontal_predictor(raw: bytearray, tile_width: int, metadata: CogMetadata) -> bytes:
    sample_bytes = _PIXEL_BYTE_WIDTH[metadata.pixel_type]
    stride = metadata.band_count
    row_bytes = tile_width * stride * sample_bytes
    if sample_bytes == 1:
        for row_start in range(0, len(raw), row_bytes):
            for idx in range(row_start + stride, min(row_start + row_bytes, len(raw))):
                raw[idx] = (raw[idx] + raw[idx - stride]) & 0xFF
        return bytes(raw)
    if sample_bytes in (_UINT16_BYTES, _UINT32_BYTES):
        fmt = "H" if sample_bytes == _UINT16_BYTES else "I"
        mask = 0xFFFF if sample_bytes == _UINT16_BYTES else 0xFFFFFFFF
        row_elems = tile_width * stride
        vals = list(struct.unpack(f"<{len(raw) // sample_bytes}{fmt}", raw))
        for row_start in range(0, len(vals), row_elems):
            for idx in range(row_start + stride, min(row_start + row_elems, len(vals))):
                vals[idx] = (vals[idx] + vals[idx - stride]) & mask
        return struct.pack(f"<{len(vals)}{fmt}", *vals)
    raise HonuaCogError("unsupported-format", f"Horizontal predictor is not supported for {metadata.pixel_type}.")


def _decompress_bounded(compressed: bytes, comp: str, max_bytes: int) -> bytes:
    if comp == "NONE":
        return bytes(compressed[:max_bytes])
    if comp == "DEFLATE":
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
        return raw
    raise HonuaCogError(
        "unsupported-format",
        f"Direct client-side COG tile decoding supports NONE and DEFLATE; got {comp!r}. "
        "Use the server tile route or durable GDAL promotion for other codecs.",
    )


def decode_tile_bytes(
    compressed: bytes,
    metadata: CogMetadata,
    tile_shape: tuple[int, int],
) -> bytes:
    """Decompress and un-predict a single COG tile into chunky raw sample bytes."""
    if metadata.planar_configuration != _CHUNKY_PLANAR_CONFIG:
        raise HonuaCogError(
            "unsupported-format",
            f"Direct client-side COG decoding requires chunky (PlanarConfiguration=1) tiles; "
            f"got PlanarConfiguration={metadata.planar_configuration}.",
        )
    if metadata.predictor not in (0, 1, _HORIZONTAL_PREDICTOR):
        raise HonuaCogError(
            "unsupported-format",
            f"Direct client-side COG decoding supports predictor 1 and 2 only; got predictor={metadata.predictor}.",
        )
    tile_w, tile_h = tile_shape
    expected = tile_w * tile_h * metadata.band_count * _PIXEL_BYTE_WIDTH[metadata.pixel_type]
    raw = _decompress_bounded(compressed, metadata.compression.upper(), expected)
    if len(raw) < expected:
        raise HonuaCogError(
            "decoder-failed",
            f"Decoded COG tile is shorter than expected ({len(raw)} < {expected} bytes).",
        )
    if metadata.predictor == _HORIZONTAL_PREDICTOR:
        return _undo_horizontal_predictor(bytearray(raw), tile_w, metadata)
    return raw


def assemble_window(
    plan: WindowPlan,
    tiles: Mapping[tuple[int, int], bytes],
    metadata: CogMetadata,
) -> bytes:
    """Resample decoded tiles into a band-major ``(bands, height, width)`` byte buffer."""
    out_w, out_h = plan.output_size
    bands = metadata.band_count
    elem_bytes = _PIXEL_BYTE_WIDTH[metadata.pixel_type]
    pixel_stride = bands * elem_bytes
    tw, th = plan.overview.tile_width, plan.overview.tile_height
    col_min, col_max = plan.src_col_bounds
    row_min, row_max = plan.src_row_bounds
    col_step = (col_max - col_min) / out_w
    row_step = (row_max - row_min) / out_h

    band_planes = [bytearray(out_w * out_h * elem_bytes) for _ in range(bands)]
    for out_y in range(out_h):
        src_y = math.floor(row_min + (out_y + 0.5) * row_step)
        if src_y < 0 or src_y >= plan.overview.height:
            continue
        ty, local_y = divmod(src_y, th)
        for out_x in range(out_w):
            src_x = math.floor(col_min + (out_x + 0.5) * col_step)
            if src_x < 0 or src_x >= plan.overview.width:
                continue
            tx, local_x = divmod(src_x, tw)
            tile_buf = tiles.get((tx, ty))
            if tile_buf is None:
                continue
            src_offset = (local_y * tw + local_x) * pixel_stride
            dst_offset = (out_y * out_w + out_x) * elem_bytes
            for band in range(bands):
                b_off = src_offset + band * elem_bytes
                band_planes[band][dst_offset : dst_offset + elem_bytes] = tile_buf[b_off : b_off + elem_bytes]
    return b"".join(band_planes)
