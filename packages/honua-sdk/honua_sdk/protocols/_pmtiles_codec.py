"""Pure PMTiles v3 binary parser, HTTP range validator, and TileJSON parser."""

from __future__ import annotations

import json
import math
import re
import struct
import zlib
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from honua_sdk._json_parse_errors import JSON_PARSE_ERRORS

from ._base import JsonObject
from ._pmtiles_models import (
    PMTILES_HEADER_SIZE,
    PMTILES_PROXY_PREFIX,
    DirectoryEntry,
    HonuaPmtilesError,
    PmtilesArchiveMetadata,
    PmtilesByteRange,
    PmtilesCompression,
    PmtilesHeader,
    PmtilesHeadInfo,
    PmtilesRangeResult,
    PmtilesTileCoords,
    PmtilesTileKind,
    PmtilesVectorLayerInfo,
    TileJsonDocument,
    TransferBudget,
)

if TYPE_CHECKING:
    import httpx

_PMTILES_V3 = 3
_HTTP_PARTIAL_CONTENT = 206
_ASCII_CTRL_MAX = 31
_ASCII_DEL = 127
_MAX_ZOOM_HILBERT = 26
_VARINT_MAX_SHIFT = 63
_BOUNDS_LEN = 4
_CENTER_LEN = 3

_CONTENT_RANGE_RE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$")
_TILE_KIND_BY_BYTE: Mapping[int, PmtilesTileKind] = {
    0: "unknown",
    1: "mvt",
    2: "png",
    3: "jpeg",
    4: "webp",
    5: "avif",
}
_COMPRESSION_BY_BYTE: Mapping[int, PmtilesCompression] = {
    0: "unknown",
    1: "none",
    2: "gzip",
    3: "brotli",
    4: "zstd",
}


def resolve_pmtiles_target(target: str) -> str:
    if not isinstance(target, str) or not target.strip():
        raise HonuaPmtilesError("invalid-request", "PMTiles target must be a non-empty string.")
    cleaned = target.strip().removeprefix("pmtiles://")
    if any(ord(ch) <= _ASCII_CTRL_MAX or ord(ch) == _ASCII_DEL for ch in cleaned) or "\\" in cleaned:
        raise HonuaPmtilesError("invalid-request", "PMTiles target contains disallowed characters.")
    if cleaned.startswith(("http://", "https://")):
        parts = urlsplit(cleaned)
        if parts.username is not None or parts.password is not None:
            raise HonuaPmtilesError("invalid-request", "PMTiles target URL must not embed credentials.")
        return cleaned
    if cleaned.startswith("//"):
        raise HonuaPmtilesError("invalid-request", "PMTiles target must not be a protocol-relative URL.")
    if any(seg in {".", ".."} for seg in cleaned.split("/")):
        raise HonuaPmtilesError("invalid-request", "PMTiles target must not contain path traversal segments.")
    return cleaned if cleaned.startswith("/") else f"{PMTILES_PROXY_PREFIX}/{cleaned.lstrip('/')}"


def range_headers(byte_range: PmtilesByteRange) -> dict[str, str]:
    end = byte_range.offset + byte_range.length - 1
    return {"Range": f"bytes={byte_range.offset}-{end}", "Accept-Encoding": "identity"}


def slice_from_prefix(prefix: bytes, byte_range: PmtilesByteRange) -> bytes | None:
    end = byte_range.offset + byte_range.length
    return prefix[byte_range.offset : end] if end <= len(prefix) else None


def parse_head_info(url: str, headers: Mapping[str, str]) -> PmtilesHeadInfo:
    lower = {k.lower(): v for k, v in headers.items()}
    raw_len = lower.get("content-length")
    size_bytes = int(raw_len) if raw_len is not None and raw_len.isdigit() else None
    return PmtilesHeadInfo(
        url=url,
        size_bytes=size_bytes,
        accept_ranges=lower.get("accept-ranges"),
        content_type=lower.get("content-type"),
        etag=lower.get("etag"),
        last_modified=lower.get("last-modified"),
    )


def validate_range_headers(
    byte_range: PmtilesByteRange, status_code: int, headers: Mapping[str, str]
) -> tuple[int, int, int | None, str, str | None, str | None]:
    """Validate status and headers of an HTTP 206 range response before reading body bytes."""
    lower = {k.lower(): v for k, v in headers.items()}
    if status_code != _HTTP_PARTIAL_CONTENT:
        raise HonuaPmtilesError("range-unsupported", f"Expected HTTP 206 Partial Content, got {status_code}.")
    encoding = lower.get("content-encoding", "").strip().lower()
    if encoding and encoding != "identity":
        raise HonuaPmtilesError("invalid-response", f"Unexpected Content-Encoding on PMTiles range: {encoding!r}.")
    content_range = lower.get("content-range", "").strip()
    match = _CONTENT_RANGE_RE.fullmatch(content_range)
    if not match:
        raise HonuaPmtilesError("invalid-response", f"Invalid or missing Content-Range header: {content_range!r}.")
    start, end = int(match.group(1)), int(match.group(2))
    total = None if match.group(3) == "*" else int(match.group(3))
    expected_len = end - start + 1
    if start != byte_range.offset or end < start or expected_len > byte_range.length:
        raise HonuaPmtilesError("invalid-response", f"PMTiles range response mismatch ({content_range}).")
    if total is not None:
        expected_end = min(byte_range.offset + byte_range.length, total) - 1
        if end != expected_end:
            raise HonuaPmtilesError("invalid-response", f"Incomplete PMTiles range response ({content_range}).")
    return start, end, total, content_range, lower.get("etag"), lower.get("last-modified")


def validate_range_response(byte_range: PmtilesByteRange, response: httpx.Response) -> PmtilesRangeResult:
    start, end, total, content_range, etag, last_modified = validate_range_headers(
        byte_range, response.status_code, response.headers
    )
    content = response.content
    if len(content) != end - start + 1:
        raise HonuaPmtilesError("invalid-response", f"PMTiles range response mismatch ({content_range}).")
    return PmtilesRangeResult(content, start, end, total, content_range, etag, last_modified)


def build_validated_range_result(
    meta: tuple[int, int, int | None, str, str | None, str | None], content: bytes
) -> PmtilesRangeResult:
    start, end, total, content_range, etag, last_modified = meta
    if len(content) != end - start + 1:
        raise HonuaPmtilesError("invalid-response", f"PMTiles range body length mismatch ({content_range}).")
    return PmtilesRangeResult(content, start, end, total, content_range, etag, last_modified)


def parse_pmtiles_header(data: bytes) -> PmtilesHeader:
    if len(data) < PMTILES_HEADER_SIZE or data[:7] != b"PMTiles":
        raise HonuaPmtilesError("invalid-archive", "Archive does not begin with a valid 127-byte PMTiles header.")
    if data[7] != _PMTILES_V3:
        raise HonuaPmtilesError("unsupported-version", f"Only PMTiles v3 is supported (got v{data[7]}).")
    (
        root_off, root_len, meta_off, meta_len, leaf_off, leaf_len,
        tile_off, tile_len, addr_cnt, entry_cnt, content_cnt,
    ) = struct.unpack_from("<11Q", data, 8)
    clustered, int_c, tile_c, tile_t, min_z, max_z = struct.unpack_from("<6B", data, 96)
    min_lon, min_lat, max_lon, max_lat = struct.unpack_from("<4i", data, 102)
    center_z, (c_lon, c_lat) = data[118], struct.unpack_from("<2i", data, 119)
    return PmtilesHeader(
        spec_version=_PMTILES_V3,
        root_dir_offset=int(root_off),
        root_dir_length=int(root_len),
        json_metadata_offset=int(meta_off),
        json_metadata_length=int(meta_len),
        leaf_dirs_offset=int(leaf_off),
        leaf_dirs_length=int(leaf_len),
        tile_data_offset=int(tile_off),
        tile_data_length=int(tile_len),
        addressed_tiles_count=int(addr_cnt),
        tile_entries_count=int(entry_cnt),
        tile_contents_count=int(content_cnt),
        clustered=bool(clustered),
        internal_compression=_COMPRESSION_BY_BYTE.get(int_c, "unknown"),
        tile_compression=_COMPRESSION_BY_BYTE.get(tile_c, "unknown"),
        tile_kind=_TILE_KIND_BY_BYTE.get(tile_t, "unknown"),
        min_zoom=int(min_z),
        max_zoom=int(max_z),
        bounds=(min_lon / 1e7, min_lat / 1e7, max_lon / 1e7, max_lat / 1e7),
        center=(c_lon / 1e7, c_lat / 1e7, int(center_z)),
    )


def decompress_internal(raw: bytes, compression: PmtilesCompression, budget: TransferBudget) -> bytes:
    if compression == "none":
        budget.add_decompressed(len(raw))
        return raw
    if compression != "gzip":
        msg = f"Unsupported PMTiles internal compression: {compression!r}."
        raise HonuaPmtilesError("unsupported-compression", msg)
    remaining = budget.limits.max_decompressed_bytes - budget.decompressed_bytes
    decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        out = decomp.decompress(raw, remaining + 1)
        if len(out) <= remaining:
            out += decomp.flush(remaining + 1 - len(out))
    except zlib.error as exc:
        raise HonuaPmtilesError("invalid-archive", "Failed to gzip-decompress PMTiles internal section.") from exc
    if len(out) > remaining or decomp.unconsumed_tail:
        raise HonuaPmtilesError("budget-exceeded", "Decompressed PMTiles internal section exceeded ceiling.")
    if not decomp.eof:
        raise HonuaPmtilesError("invalid-archive", "Truncated gzip stream in PMTiles internal section.")
    budget.add_decompressed(len(out))
    return out


def _strict_opt_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _finite_float_tuple(raw: Any, length: int) -> tuple[float, ...] | None:
    if not isinstance(raw, list) or len(raw) != length:
        return None
    out: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
            return None
        out.append(float(item))
    return tuple(out)


def parse_vector_layers(raw: Any) -> tuple[PmtilesVectorLayerInfo, ...]:
    if not isinstance(raw, list):
        return ()
    layers = []
    for entry in raw:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("id"), str) or not entry["id"]:
            continue
        f_raw = entry.get("fields")
        layers.append(
            PmtilesVectorLayerInfo(
                id=entry["id"],
                description=entry.get("description") if isinstance(entry.get("description"), str) else None,
                min_zoom=_strict_opt_int(entry.get("minzoom")),
                max_zoom=_strict_opt_int(entry.get("maxzoom")),
                fields={str(k): str(v) for k, v in f_raw.items()} if isinstance(f_raw, Mapping) else {},
            )
        )
    return tuple(layers)


def parse_metadata_json(raw_bytes: bytes) -> JsonObject:
    if not raw_bytes:
        return {}
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except JSON_PARSE_ERRORS as exc:
        raise HonuaPmtilesError("invalid-metadata", "PMTiles archive metadata is not valid JSON.") from exc
    if not isinstance(parsed, dict):
        raise HonuaPmtilesError("invalid-metadata", "PMTiles archive metadata must be a JSON object.")
    return parsed


def assemble_archive_metadata(
    url: str, header: PmtilesHeader, meta_and_budget: tuple[bytes, TransferBudget]
) -> PmtilesArchiveMetadata:
    raw_meta, budget = meta_and_budget
    decoded = decompress_internal(raw_meta, header.internal_compression, budget) if raw_meta else b""
    meta = parse_metadata_json(decoded)
    attr = meta.get("attribution") if isinstance(meta.get("attribution"), str) else None
    return PmtilesArchiveMetadata(
        url=url,
        header=header,
        tile_kind=header.tile_kind,
        bounds=header.bounds,
        min_zoom=header.min_zoom,
        max_zoom=header.max_zoom,
        center=header.center,
        vector_layers=parse_vector_layers(meta.get("vector_layers")),
        attribution=attr,
        validator=budget.validator,
        transfer=budget.snapshot(),
        raw_metadata=meta,
    )


def parse_tilejson(raw: JsonObject) -> TileJsonDocument:
    t_raw = raw.get("tiles")
    raw_bounds = _finite_float_tuple(raw.get("bounds"), _BOUNDS_LEN)
    bounds = (raw_bounds[0], raw_bounds[1], raw_bounds[2], raw_bounds[3]) if raw_bounds is not None else None
    raw_center = _finite_float_tuple(raw.get("center"), _CENTER_LEN)
    center = (raw_center[0], raw_center[1], raw_center[2]) if raw_center is not None else None
    return TileJsonDocument(
        tilejson=str(raw.get("tilejson", "3.0.0")),
        tiles=tuple(str(t) for t in t_raw) if isinstance(t_raw, list) else (),
        name=raw.get("name") if isinstance(raw.get("name"), str) else None,
        description=raw.get("description") if isinstance(raw.get("description"), str) else None,
        scheme=str(raw.get("scheme", "xyz")),
        min_zoom=_strict_opt_int(raw.get("minzoom")),
        max_zoom=_strict_opt_int(raw.get("maxzoom")),
        bounds=bounds,
        center=center,
        vector_layers=parse_vector_layers(raw.get("vector_layers")),
        style=raw.get("style") if isinstance(raw.get("style"), str) else None,
        raw=raw,
    )


def zxy_to_tile_id(coords: PmtilesTileCoords) -> int:
    z, x, y = coords.z, coords.x, coords.y
    if z < 0 or z > _MAX_ZOOM_HILBERT or x < 0 or y < 0 or x >= (1 << z) or y >= (1 << z):
        raise HonuaPmtilesError("invalid-request", f"Invalid tile coordinates: ({z}, {x}, {y}).")
    if z == 0:
        return 0
    acc, tx, ty, d, s = ((1 << (2 * z)) - 1) // 3, x, y, 0, 1 << (z - 1)
    while s > 0:
        rx, ry = (1 if (tx & s) else 0), (1 if (ty & s) else 0)
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                tx, ty = s - 1 - tx, s - 1 - ty
            tx, ty = ty, tx
        s >>= 1
    return acc + d


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result, shift = 0, 0
    while pos < len(buf):
        byte, pos = buf[pos], pos + 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
        if shift > _VARINT_MAX_SHIFT:
            break
    raise HonuaPmtilesError("invalid-archive", "Truncated or overflowing varint in PMTiles directory.")


def parse_directory(buf: bytes) -> tuple[DirectoryEntry, ...]:
    n, pos = _read_varint(buf, 0)
    tids: list[int] = []
    rls: list[int] = []
    lens: list[int] = []
    entries: list[DirectoryEntry] = []
    last_id = 0
    for _ in range(n):
        delta, pos = _read_varint(buf, pos)
        last_id += delta
        tids.append(last_id)
    for target in (rls, lens):
        for _ in range(n):
            val, pos = _read_varint(buf, pos)
            target.append(val)
    for i in range(n):
        raw_off, pos = _read_varint(buf, pos)
        if raw_off == 0:
            if i == 0:
                raise HonuaPmtilesError("invalid-archive", "First PMTiles directory entry cannot omit offset.")
            off = entries[i - 1].offset + entries[i - 1].length
        else:
            off = raw_off - 1
        entries.append(DirectoryEntry(tids[i], off, lens[i], rls[i]))
    return tuple(entries)


def find_tile_entry(entries: tuple[DirectoryEntry, ...], tile_id: int) -> DirectoryEntry | None:
    lo, hi = 0, len(entries) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if entries[mid].tile_id == tile_id:
            return entries[mid]
        if entries[mid].tile_id < tile_id:
            lo = mid + 1
        else:
            hi = mid - 1
    if hi >= 0 and (entries[hi].run_length == 0 or tile_id - entries[hi].tile_id < entries[hi].run_length):
        return entries[hi]
    return None


def lookup_directory_entry(
    raw_dir: bytes, hdr: PmtilesHeader, ctx: tuple[TransferBudget, int]
) -> DirectoryEntry | None:
    budget, tile_id = ctx
    return find_tile_entry(parse_directory(decompress_internal(raw_dir, hdr.internal_compression, budget)), tile_id)


def tilejson_path(layer_id: int | str) -> str:
    if isinstance(layer_id, int) and not isinstance(layer_id, bool):
        if layer_id < 0:
            raise HonuaPmtilesError("invalid-request", "layer_id must be a non-negative integer.")
        return f"/tiles/{layer_id}/tile.json"
    if isinstance(layer_id, str) and layer_id.strip():
        cleaned = layer_id.strip()
        if any(ord(ch) <= _ASCII_CTRL_MAX or ord(ch) == _ASCII_DEL for ch in cleaned) or "\\" in cleaned:
            raise HonuaPmtilesError("invalid-request", "TileJSON target contains disallowed characters.")
        parts = urlsplit(cleaned)
        if cleaned.startswith(("http://", "https://")):
            if parts.username is not None or parts.password is not None:
                raise HonuaPmtilesError("invalid-request", "TileJSON target URL must not embed credentials.")
            return cleaned
        if any(seg in {".", ".."} for seg in parts.path.split("/")):
            raise HonuaPmtilesError("invalid-request", "TileJSON target must not contain path traversal segments.")
        return cleaned
    raise HonuaPmtilesError("invalid-request", "layer_id must be a non-negative int or TileJSON path/URL.")
