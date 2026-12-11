#!/usr/bin/env python3
"""Write a small Cloud Optimized GeoTIFF in EPSG:3857 over the seeded San Francisco extent.

Managed COG tile serving accepts Web Mercator, internally tiled sources whose full-resolution tiles sit
on the WebMercatorQuad grid. The file is one uint8 band, 512x512 at zoom 16 resolution with one 256x256
overview, uncompressed 256x256 tiles, IFDs first and tile data after them. Its full-resolution tiles are
WebMercatorQuad z=16 x=10482..10483 y=25332..25333 (the overview is z=15 x=5241 y=12666). Pixel values
are a diagonal gradient so rendered tiles are never blank. Standard library only.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

TILE = 256
#: Full-resolution width and height: two by two WebMercatorQuad tiles at the seeded zoom.
FULL_SIZE = 2 * TILE
WEB_MERCATOR_EXTENT = 20037508.342789244
ZOOM, TILE_X, TILE_Y = 16, 10482, 25332
PIXEL_METERS = 2 * WEB_MERCATOR_EXTENT / (TILE * 2**ZOOM)
ORIGIN_X = -WEB_MERCATOR_EXTENT + TILE_X * TILE * PIXEL_METERS
ORIGIN_Y = WEB_MERCATOR_EXTENT - TILE_Y * TILE * PIXEL_METERS
SHORT, LONG, DOUBLE = 3, 4, 12
_TYPE_SIZES = {SHORT: 2, LONG: 4, DOUBLE: 8}
_TYPE_CODES = {SHORT: "H", LONG: "I", DOUBLE: "d"}
_GEO_KEYS = [1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 3857]


def _tiles(size: int, scale: int) -> list[bytes]:
    tiles = []
    for tile_row in range(size // TILE):
        for tile_col in range(size // TILE):
            pixels = bytearray()
            for row in range(TILE):
                y = (tile_row * TILE + row) * scale
                pixels.extend(((tile_col * TILE + col) * scale + y) // 4 % 256 for col in range(TILE))
            tiles.append(bytes(pixels))
    return tiles


def _ifd_tags(size: int, offsets: list[int], counts: list[int]) -> list[tuple[int, int, list[float]]]:
    overview = size < FULL_SIZE
    tags: list[tuple[int, int, list[float]]] = [
        (254, LONG, [1 if overview else 0]), (256, LONG, [size]), (257, LONG, [size]), (258, SHORT, [8]),
        (259, SHORT, [1]), (262, SHORT, [1]), (277, SHORT, [1]), (284, SHORT, [1]), (322, SHORT, [TILE]),
        (323, SHORT, [TILE]), (324, LONG, list(offsets)), (325, LONG, list(counts)), (339, SHORT, [1]),
    ]
    if not overview:
        tags += [(33550, DOUBLE, [PIXEL_METERS, PIXEL_METERS, 0.0]),
                 (33922, DOUBLE, [0.0, 0.0, 0.0, ORIGIN_X, ORIGIN_Y, 0.0]),
                 (34735, SHORT, list(_GEO_KEYS))]
    return tags


#: TIFF IFD entries hold values of up to four bytes inline; larger values go to an overflow area.
_INLINE_BYTES = 4


def _ifd_size(tags: list[tuple[int, int, list[float]]]) -> int:
    sizes = (_TYPE_SIZES[kind] * len(values) for _, kind, values in tags)
    overflow = sum(size for size in sizes if size > _INLINE_BYTES)
    return 2 + 12 * len(tags) + 4 + overflow


def _encode_ifd(start: int, tags: list[tuple[int, int, list[float]]], next_ifd: int) -> bytes:
    entries, overflow = bytearray(struct.pack("<H", len(tags))), bytearray()
    overflow_at = start + 2 + 12 * len(tags) + 4
    for tag, kind, values in tags:
        packed = struct.pack(f"<{len(values)}{_TYPE_CODES[kind]}", *values)
        if len(packed) <= _INLINE_BYTES:
            entries += struct.pack("<HHI", tag, kind, len(values)) + packed.ljust(_INLINE_BYTES, b"\0")
        else:
            entries += struct.pack("<HHII", tag, kind, len(values), overflow_at + len(overflow))
            overflow += packed
    return bytes(entries + struct.pack("<I", next_ifd) + overflow)


def build(path: Path) -> None:
    levels = [(FULL_SIZE, _tiles(FULL_SIZE, 1)), (FULL_SIZE // 2, _tiles(FULL_SIZE // 2, 2))]
    placeholder = [_ifd_tags(size, [0] * len(tiles), [0] * len(tiles)) for size, tiles in levels]
    ifd_starts = [8, 8 + _ifd_size(placeholder[0])]
    data_at = ifd_starts[1] + _ifd_size(placeholder[1])
    output, data = bytearray(struct.pack("<2sHI", b"II", 42, ifd_starts[0])), bytearray()
    for index, (size, tiles) in enumerate(levels):
        offsets = []
        for tile in tiles:
            offsets.append(data_at + len(data))
            data += tile
        tags = _ifd_tags(size, offsets, [len(tile) for tile in tiles])
        next_ifd = ifd_starts[index + 1] if index + 1 < len(levels) else 0
        output += _encode_ifd(ifd_starts[index], tags, next_ifd)
    path.write_bytes(bytes(output + data))


if __name__ == "__main__":
    build(Path(sys.argv[1]))
