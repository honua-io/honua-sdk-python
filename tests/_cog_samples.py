"""Small Cloud-Optimized GeoTIFFs, and an HTTP Range server for them."""

from __future__ import annotations

import struct
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx


def range_transport(
    payload: bytes,
    log: list[dict[str, Any]] | None = None,
    *,
    etag_after: tuple[int, str] | None = None,
) -> httpx.MockTransport:
    """Serve *payload* over HTTP Range requests, noting each request in *log*."""
    requests = [] if log is None else log
    default_etag = '"cog-etag-v1"'

    def handler(request: httpx.Request) -> httpx.Response:
        range_header = request.headers.get("range")
        requests.append({"method": request.method, "url": str(request.url), "range": range_header})
        if not range_header or not range_header.startswith("bytes="):
            return httpx.Response(200, content=payload, headers={"etag": default_etag})
        start_s, end_s = range_header.removeprefix("bytes=").split("-", 1)
        start, end = int(start_s), min(int(end_s), len(payload) - 1)
        active_etag = etag_after[1] if etag_after and len(requests) >= etag_after[0] else default_etag
        return httpx.Response(
            206,
            content=payload[start : end + 1],
            headers={"Content-Range": f"bytes {start}-{end}/{len(payload)}", "ETag": active_etag},
        )

    return httpx.MockTransport(handler)


_SHORT, _LONG, _DOUBLE, _ASCII = 3, 4, 12, 2
_INLINE_BYTES = 4
_SAMPLE_FORMATS = {"b": 2, "h": 2, "i": 2, "f": 3, "d": 3}
_WEB_MERCATOR_KEYS = struct.pack("<16H", 1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 3857)


@dataclass(frozen=True)
class TileLayout:
    """How a sample file stores its pixels: *code* is the ``struct`` code of one sample."""

    code: str
    tile_size: int
    tiles_across: int
    nodata: str | None


def write_tiled_geotiff(tiles: Sequence[Sequence[float] | None], layout: TileLayout) -> bytes:
    """Write one uncompressed band of 10 m pixels with its top left corner at (1000, 2000).

    *tiles* are row by row, and ``None`` is a tile the file leaves out.
    """
    code, tile_size, tiles_across = layout.code, layout.tile_size, layout.tiles_across
    payloads = [b"" if tile is None else struct.pack(f"<{len(tile)}{code}", *tile) for tile in tiles]
    rows = len(tiles) // tiles_across
    tags: list[tuple[int, int, int, bytes]] = [
        (256, _LONG, 1, struct.pack("<I", tiles_across * tile_size)),
        (257, _LONG, 1, struct.pack("<I", rows * tile_size)),
        (258, _SHORT, 1, struct.pack("<H", struct.calcsize(f"<{code}") * 8)),
        (259, _SHORT, 1, struct.pack("<H", 1)),
        (262, _SHORT, 1, struct.pack("<H", 1)),
        (277, _SHORT, 1, struct.pack("<H", 1)),
        (284, _SHORT, 1, struct.pack("<H", 1)),
        (322, _LONG, 1, struct.pack("<I", tile_size)),
        (323, _LONG, 1, struct.pack("<I", tile_size)),
        (324, _LONG, len(tiles), bytes(4 * len(tiles))),
        (325, _LONG, len(tiles), struct.pack(f"<{len(tiles)}I", *map(len, payloads))),
        (339, _SHORT, 1, struct.pack("<H", _SAMPLE_FORMATS.get(code, 1))),
        (33550, _DOUBLE, 3, struct.pack("<3d", 10.0, 10.0, 0.0)),
        (33922, _DOUBLE, 6, struct.pack("<6d", 0.0, 0.0, 0.0, 1000.0, 2000.0, 0.0)),
        (34735, _SHORT, 16, _WEB_MERCATOR_KEYS),
    ]
    if layout.nodata is not None:
        text = layout.nodata.encode("ascii") + b"\0"
        tags.append((42113, _ASCII, len(text), text))

    values_at = 8 + 2 + 12 * len(tags) + 4
    pixels_at = values_at + sum(len(value) for *_, value in tags if len(value) > _INLINE_BYTES)
    offsets, position = [], pixels_at
    for payload in payloads:
        offsets.append(position if payload else 0)
        position += len(payload)

    entries, values = bytearray(), bytearray()
    for tag, kind, count, stored in tags:
        value = struct.pack(f"<{len(offsets)}I", *offsets) if tag == 324 else stored
        entries += struct.pack("<HHI", tag, kind, count)
        if len(value) <= _INLINE_BYTES:
            entries += value.ljust(_INLINE_BYTES, b"\0")
        else:
            entries += struct.pack("<I", values_at + len(values))
            values += value
    header = struct.pack("<2sHIH", b"II", 42, 8, len(tags))
    return header + bytes(entries) + bytes(4) + bytes(values) + b"".join(payloads)
