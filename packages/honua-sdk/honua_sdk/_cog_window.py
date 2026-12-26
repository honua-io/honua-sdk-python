"""COG overview selection, tile decompression, and bounded spatial window assembly."""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from ._cog_codecs import TileDecodeSpec, complete_jpeg_tile, decompress_tile_payload, undo_floating_point_predictor
from ._cog_models import CogMask, CogMetadata, CogOverviewLevel
from ._cog_nodata import WindowNodata, mask_nodata_samples, sample_bytes
from .errors import HonuaCogError

_HORIZONTAL_PREDICTOR = 2
_FLOATING_POINT_PREDICTOR = 3
_CHUNKY_PLANAR_CONFIG = 1
_UINT16_BYTES = 2
_UINT32_BYTES = 4
_BITS_PER_BYTE = 8
_OUTPUT_SIZE_LEN = 2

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
    """Resolved overview level, tile byte ranges, pixel mapping, and nodata for a window read."""

    overview: CogOverviewLevel
    bbox: tuple[float, float, float, float]
    output_size: tuple[int, int]
    geo_transform: tuple[float, float, float, float, float, float]
    src_cols: tuple[int, ...]
    src_rows: tuple[int, ...]
    tiles: tuple[TileSliceTarget, ...]
    mask_tiles: tuple[TileSliceTarget, ...] = ()
    nodata: WindowNodata | None = None

    @property
    def has_missing_pixels(self) -> bool:
        """Whether an output pixel lies outside the image or in a tile the file does not contain."""
        level = self.overview
        if min(self.src_cols) < 0 or max(self.src_cols) >= level.width:
            return True
        if min(self.src_rows) < 0 or max(self.src_rows) >= level.height:
            return True
        tile_cols = {col // level.tile_width for col in self.src_cols}
        tile_rows = {row // level.tile_height for row in self.src_rows}
        present = {(tile.tile_col, tile.tile_row) for tile in self.tiles}
        return any((col, row) not in present for col in tile_cols for row in tile_rows)


@dataclass(frozen=True, slots=True)
class DecodedTiles:
    """Decoded image tiles and mask tiles by their column and row."""

    image: dict[tuple[int, int], bytes] = field(default_factory=dict)
    mask: dict[tuple[int, int], bytes] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class WindowSamples:
    """Band-major samples of a window, which of them are valid, and the value of those that are not."""

    raw_samples: bytes
    valid_mask: bytes
    nodata: int | float | None


def _source_indices(start: float, stop: float, count: int) -> tuple[int, ...]:
    """Return the source row or column nearest to the centre of each output row or column."""
    step = (stop - start) / count
    return tuple(math.floor(start + (index + 0.5) * step) for index in range(count))


def _select_overview(
    metadata: CogMetadata,
    bbox: tuple[float, float, float, float],
    output_size: tuple[int, int],
) -> tuple[CogOverviewLevel, tuple[float, float, float, float, float, float]]:
    if metadata.geo_transform is None or not metadata.overviews:
        raise HonuaCogError("unsupported-extent", "COG lacks georeferencing or tiled overviews.")
    ox, px, rot_x, oy, rot_y, py = metadata.geo_transform
    if rot_x != 0.0 or rot_y != 0.0:
        raise HonuaCogError(
            "unsupported-extent",
            "Rotated or sheared images cannot be read by window. Warp the file to a north-up grid first.",
        )
    if px == 0.0 or py == 0.0:
        raise HonuaCogError("unsupported-extent", "The pixels of this COG have no size.")
    target_px_x = (bbox[2] - bbox[0]) / output_size[0]
    target_px_y = (bbox[3] - bbox[1]) / output_size[1]
    chosen = metadata.overviews[0]
    chosen_gt = metadata.geo_transform
    for level in metadata.overviews[1:]:
        if level.width <= 0 or level.height <= 0:
            continue
        if metadata.overviews[0].mask is not None and level.mask is None:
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
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in bbox):
        raise ValueError("bbox coordinates must be finite numbers.")
    if len(output_size) != _OUTPUT_SIZE_LEN or any(
        isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in output_size
    ):
        raise ValueError("output_size must be a pair of positive integers.")
    overview, gt = _select_overview(metadata, bbox, output_size)
    ox, px, _, oy, _, py = gt
    col_a, col_b = (bbox[0] - ox) / px, (bbox[2] - ox) / px
    row_a, row_b = (bbox[3] - oy) / py, (bbox[1] - oy) / py
    if not all(math.isfinite(v) for v in (col_a, col_b, row_a, row_b)):
        raise ValueError("bbox overflows the image pixel grid.")
    col_min, col_max = min(col_a, col_b), max(col_a, col_b)
    row_min, row_max = min(row_a, row_b), max(row_a, row_b)
    if not (math.isfinite(col_max - col_min) and math.isfinite(row_max - row_min)):
        raise ValueError("bbox span overflows the image pixel grid.")

    if overview.mask is not None:
        _check_mask(overview.mask)
    pixels = (col_min, row_min, col_max, row_max)
    image_size = (overview.width, overview.height)
    return WindowPlan(
        overview=overview,
        bbox=bbox,
        output_size=output_size,
        geo_transform=gt,
        src_cols=_source_indices(col_min, col_max, output_size[0]),
        src_rows=_source_indices(row_min, row_max, output_size[1]),
        tiles=_intersecting_tiles(overview, image_size, pixels),
        mask_tiles=() if overview.mask is None else _intersecting_tiles(overview.mask, image_size, pixels),
    )


def _check_mask(mask: CogMask) -> None:
    if mask.bits_per_sample != 1 or mask.tile_width <= 0 or mask.tile_height <= 0:
        raise HonuaCogError("unsupported-format", "The internal mask of this COG is not made of tiles of single bits.")


def _intersecting_tiles(
    grid: CogOverviewLevel | CogMask,
    image_size: tuple[int, int],
    pixels: tuple[float, float, float, float],
) -> tuple[TileSliceTarget, ...]:
    """Return the stored tiles of *grid* that hold part of the ``(left, top, right, bottom)`` range of *pixels*."""
    left, top, right, bottom = pixels
    tiles_across = math.ceil(image_size[0] / grid.tile_width)
    tiles_down = math.ceil(image_size[1] / grid.tile_height)
    tx_start = max(0, math.floor(left / grid.tile_width))
    tx_end = min(tiles_across - 1, math.floor(max(right - 1e-9, left) / grid.tile_width))
    ty_start = max(0, math.floor(top / grid.tile_height))
    ty_end = min(tiles_down - 1, math.floor(max(bottom - 1e-9, top) / grid.tile_height))

    targets: list[TileSliceTarget] = []
    for ty in range(ty_start, ty_end + 1):
        for tx in range(tx_start, tx_end + 1):
            tile_idx = ty * tiles_across + tx
            if tile_idx >= len(grid.tile_offsets) or tile_idx >= len(grid.tile_byte_counts):
                continue
            byte_len = grid.tile_byte_counts[tile_idx]
            if byte_len > 0:
                targets.append(
                    TileSliceTarget(tile_col=tx, tile_row=ty, offset=grid.tile_offsets[tile_idx], length=byte_len)
                )
    return tuple(targets)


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


def decode_tile_bytes(
    compressed: bytes,
    metadata: CogMetadata,
    tile_shape: tuple[int, int],
) -> bytes:
    """Decompress and un-predict a single COG tile into chunky raw sample bytes."""
    if metadata.byte_order != "<":
        raise HonuaCogError(
            "unsupported-format",
            "Big-endian (MM) COG tiles are not supported for direct client-side decoding.",
        )
    if metadata.planar_configuration != _CHUNKY_PLANAR_CONFIG:
        raise HonuaCogError(
            "unsupported-format",
            f"Direct client-side COG decoding requires chunky (PlanarConfiguration=1) tiles; "
            f"got PlanarConfiguration={metadata.planar_configuration}.",
        )
    if metadata.predictor not in (0, 1, _HORIZONTAL_PREDICTOR, _FLOATING_POINT_PREDICTOR):
        raise HonuaCogError(
            "unsupported-format",
            f"Direct client-side COG decoding supports predictor 1, 2, and 3 only; got predictor={metadata.predictor}.",
        )
    tile_w, tile_h = tile_shape
    expected = tile_w * tile_h * metadata.band_count * _PIXEL_BYTE_WIDTH[metadata.pixel_type]
    spec = TileDecodeSpec(metadata=metadata, tile_width=tile_w, tile_height=tile_h, expected_bytes=expected)
    raw = decompress_tile_payload(compressed, metadata.compression.upper(), spec)
    if len(raw) < expected:
        raise HonuaCogError(
            "decoder-failed",
            f"Decoded COG tile is shorter than expected ({len(raw)} < {expected} bytes).",
        )
    if metadata.predictor == _HORIZONTAL_PREDICTOR:
        return _undo_horizontal_predictor(bytearray(raw), tile_w, metadata)
    if metadata.predictor == _FLOATING_POINT_PREDICTOR:
        return undo_floating_point_predictor(bytearray(raw), tile_w, metadata)
    return raw


def decode_level_tile(compressed: bytes, metadata: CogMetadata, level: CogOverviewLevel) -> bytes:
    """Decode one tile of *level*, as that level stores it and with the JPEG tables that its tiles share."""
    storage = replace(
        metadata,
        compression=metadata.compression if level.compression is None else level.compression,
        predictor=metadata.predictor if level.predictor is None else level.predictor,
        photometric=metadata.photometric if level.photometric is None else level.photometric,
    )
    if storage.compression.upper() == "JPEG":
        compressed = complete_jpeg_tile(compressed, level.jpeg_tables, storage)
    return decode_tile_bytes(compressed, storage, (level.tile_width, level.tile_height))


def decode_mask_tile(compressed: bytes, metadata: CogMetadata, mask: CogMask) -> bytes:
    """Decompress one tile of an internal mask into rows of single bits."""
    expected = mask.decoded_tile_bytes
    single_bits = replace(metadata, band_count=1, bits_per_sample=1, pixel_type="uint8", photometric=1)
    spec = TileDecodeSpec(single_bits, mask.tile_width, mask.tile_height, expected)
    raw = decompress_tile_payload(compressed, mask.compression, spec)
    if len(raw) < expected:
        raise HonuaCogError(
            "decoder-failed", f"Decoded COG mask tile is shorter than expected ({len(raw)} < {expected} bytes)."
        )
    return raw


def _is_masked(mask: CogMask, tiles: Mapping[tuple[int, int], bytes], pixel: tuple[int, int]) -> bool:
    col, row = pixel
    tile_col, local_col = divmod(col, mask.tile_width)
    tile_row, local_row = divmod(row, mask.tile_height)
    tile = tiles.get((tile_col, tile_row))
    if tile is None:
        return True
    byte, bit = divmod(local_col, _BITS_PER_BYTE)
    return not tile[local_row * mask.row_bytes + byte] & (0x80 >> bit)


def assemble_window(
    plan: WindowPlan,
    tiles: DecodedTiles,
    metadata: CogMetadata,
) -> WindowSamples:
    """Resample decoded tiles into band-major ``(bands, height, width)`` samples.

    Pixels that are missing or hidden by a mask get the nodata value.
    Without one, a hidden pixel keeps its stored value.
    """
    mask = plan.overview.mask
    nodata = plan.nodata
    out_w, out_h = plan.output_size
    bands = metadata.band_count
    elem_bytes = _PIXEL_BYTE_WIDTH[metadata.pixel_type]
    pixel_stride = bands * elem_bytes
    tw, th = plan.overview.tile_width, plan.overview.tile_height

    fill = bytes(elem_bytes) if nodata is None else sample_bytes(nodata.value, metadata.pixel_type)
    band_planes = [bytearray(fill * (out_w * out_h)) for _ in range(bands)]
    is_present = bytearray(out_w * out_h)
    for out_y, src_y in enumerate(plan.src_rows):
        if src_y < 0 or src_y >= plan.overview.height:
            continue
        ty, local_y = divmod(src_y, th)
        for out_x, src_x in enumerate(plan.src_cols):
            if src_x < 0 or src_x >= plan.overview.width:
                continue
            tx, local_x = divmod(src_x, tw)
            tile_buf = tiles.image.get((tx, ty))
            if tile_buf is None:
                continue
            is_masked = mask is not None and _is_masked(mask, tiles.mask, (src_x, src_y))
            if is_masked and nodata is not None:
                continue
            is_present[out_y * out_w + out_x] = not is_masked
            src_offset = (local_y * tw + local_x) * pixel_stride
            dst_offset = (out_y * out_w + out_x) * elem_bytes
            for band in range(bands):
                b_off = src_offset + band * elem_bytes
                band_planes[band][dst_offset : dst_offset + elem_bytes] = tile_buf[b_off : b_off + elem_bytes]
    raw_samples = b"".join(band_planes)
    if nodata is not None and nodata.is_declared:
        valid_mask = mask_nodata_samples(raw_samples, nodata.value, metadata.pixel_type)
    else:
        valid_mask = bytes(is_present) * bands
        if 0 not in is_present:
            nodata = None
    return WindowSamples(raw_samples, valid_mask, None if nodata is None else nodata.value)
