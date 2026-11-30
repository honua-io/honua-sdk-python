"""Data models, errors, and transfer budget tracking for PMTiles v3 clients."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from honua_sdk.errors import HonuaError

from ._base import JsonObject

PmtilesTileKind = Literal["mvt", "png", "jpeg", "webp", "avif", "unknown"]
PmtilesCompression = Literal["unknown", "none", "gzip", "brotli", "zstd"]

PMTILES_HEADER_SIZE = 127
PMTILES_INITIAL_READ_BYTES = 16_384
PMTILES_CONTENT_TYPE = "application/vnd.pmtiles"
PMTILES_PROXY_PREFIX = "/api/v1/tiles/pmtiles"
DEFAULT_PMTILES_MAX_REQUESTS = 8
DEFAULT_PMTILES_MAX_RANGE_BYTES = 4 * 1024 * 1024
DEFAULT_PMTILES_MAX_TOTAL_BYTES = 16 * 1024 * 1024
DEFAULT_PMTILES_MAX_DECOMPRESSED_BYTES = 4 * 1024 * 1024

_TILE_CONTENT_TYPE: Mapping[PmtilesTileKind, str] = {
    "mvt": "application/vnd.mapbox-vector-tile",
    "png": "image/png",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "avif": "image/avif",
    "unknown": "application/octet-stream",
}


class HonuaPmtilesError(HonuaError):
    """Typed client-boundary error for PMTiles range, budget, or format violations."""

    def __init__(self, code: str, message: str, detail: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.detail: Mapping[str, Any] = dict(detail or {})


@dataclass(frozen=True, slots=True)
class PmtilesLimits:
    """Hard transfer ceilings for bounded PMTiles HTTP range reads."""

    max_requests: int = DEFAULT_PMTILES_MAX_REQUESTS
    max_range_bytes: int = DEFAULT_PMTILES_MAX_RANGE_BYTES
    max_total_bytes: int = DEFAULT_PMTILES_MAX_TOTAL_BYTES
    max_decompressed_bytes: int = DEFAULT_PMTILES_MAX_DECOMPRESSED_BYTES


@dataclass(frozen=True, slots=True)
class PmtilesByteRange:
    """Requested zero-based byte window ``[offset, offset + length - 1]``."""

    offset: int
    length: int


@dataclass(frozen=True, slots=True)
class PmtilesTileCoords:
    """Slippy-map tile coordinates ``(z, x, y)``."""

    z: int
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class PmtilesHeadInfo:
    """Metadata reported by an HTTP ``HEAD`` probe against a PMTiles archive."""

    url: str
    size_bytes: int | None
    accept_ranges: str | None
    content_type: str | None
    etag: str | None
    last_modified: str | None


@dataclass(frozen=True, slots=True)
class PmtilesRangeRecord:
    """Audit record for one accepted HTTP 206 byte range transfer."""

    offset: int
    length: int
    bytes_received: int
    content_range: str
    validator: str | None = None


@dataclass(frozen=True, slots=True)
class PmtilesTransferLedger:
    """Deterministic transfer accounting for one PMTiles operation."""

    requests: int
    bytes_fetched: int
    decompressed_bytes: int
    ranges: tuple[PmtilesRangeRecord, ...]


@dataclass(frozen=True, slots=True)
class PmtilesRangeResult:
    """Verified HTTP 206 byte range response."""

    content: bytes
    offset: int
    end: int
    total_size: int | None
    content_range: str
    etag: str | None
    last_modified: str | None


@dataclass(frozen=True, slots=True)
class PmtilesHeader:
    """Parsed 127-byte PMTiles v3 binary header."""

    spec_version: int
    root_dir_offset: int
    root_dir_length: int
    json_metadata_offset: int
    json_metadata_length: int
    leaf_dirs_offset: int
    leaf_dirs_length: int
    tile_data_offset: int
    tile_data_length: int
    addressed_tiles_count: int
    tile_entries_count: int
    tile_contents_count: int
    clustered: bool
    internal_compression: PmtilesCompression
    tile_compression: PmtilesCompression
    tile_kind: PmtilesTileKind
    min_zoom: int
    max_zoom: int
    bounds: tuple[float, float, float, float]
    center: tuple[float, float, int]


@dataclass(frozen=True, slots=True)
class PmtilesVectorLayerInfo:
    """One vector layer advertised inside PMTiles or TileJSON metadata."""

    id: str
    description: str | None = None
    min_zoom: int | None = None
    max_zoom: int | None = None
    fields: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PmtilesArchiveMetadata:
    """Combined PMTiles v3 header, parsed metadata JSON, and transfer ledger."""

    url: str
    header: PmtilesHeader
    tile_kind: PmtilesTileKind
    bounds: tuple[float, float, float, float]
    min_zoom: int
    max_zoom: int
    center: tuple[float, float, int]
    vector_layers: tuple[PmtilesVectorLayerInfo, ...]
    attribution: str | None
    validator: str | None
    transfer: PmtilesTransferLedger
    raw_metadata: JsonObject = field(repr=False)


@dataclass(frozen=True, slots=True)
class PmtilesTileResult:
    """Resolved tile payload fetched via bounded HTTP byte ranges."""

    content: bytes
    content_type: str
    tile_kind: PmtilesTileKind
    compression: PmtilesCompression
    coords: PmtilesTileCoords
    etag: str | None
    transfer: PmtilesTransferLedger


@dataclass(frozen=True, slots=True)
class TileJsonDocument:
    """Parsed TileJSON 3.0.0 discovery document from ``/tiles/{layerId}/tile.json``."""

    tilejson: str
    tiles: tuple[str, ...]
    name: str | None = None
    description: str | None = None
    scheme: str = "xyz"
    min_zoom: int | None = None
    max_zoom: int | None = None
    bounds: tuple[float, float, float, float] | None = None
    center: tuple[float, float, float] | None = None
    vector_layers: tuple[PmtilesVectorLayerInfo, ...] = ()
    style: str | None = None
    raw: JsonObject = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    """Internal PMTiles v3 directory entry."""

    tile_id: int
    offset: int
    length: int
    run_length: int


def tile_content_type(tile_kind: PmtilesTileKind) -> str:
    return _TILE_CONTENT_TYPE.get(tile_kind, "application/octet-stream")


def normalize_limits(limits: PmtilesLimits | None) -> PmtilesLimits:
    src = limits or PmtilesLimits()
    specs = (
        ("max_requests", src.max_requests, DEFAULT_PMTILES_MAX_REQUESTS),
        ("max_range_bytes", src.max_range_bytes, DEFAULT_PMTILES_MAX_RANGE_BYTES),
        ("max_total_bytes", src.max_total_bytes, DEFAULT_PMTILES_MAX_TOTAL_BYTES),
        ("max_decompressed_bytes", src.max_decompressed_bytes, DEFAULT_PMTILES_MAX_DECOMPRESSED_BYTES),
    )
    resolved: dict[str, int] = {}
    for name, val, cap in specs:
        if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
            raise HonuaPmtilesError("invalid-request", f"{name} must be a positive integer.")
        resolved[name] = min(val, cap)
    return PmtilesLimits(**resolved)


class TransferBudget:
    """Tracks cumulative request, byte, and validator invariants across range reads."""

    def __init__(self, limits: PmtilesLimits) -> None:
        self.limits = normalize_limits(limits)
        self.requests = 0
        self.bytes_fetched = 0
        self.decompressed_bytes = 0
        self.validator: str | None = None
        self._records: list[PmtilesRangeRecord] = []

    def reserve_request(self, byte_range: PmtilesByteRange) -> None:
        if byte_range.offset < 0 or byte_range.length <= 0:
            raise HonuaPmtilesError("invalid-request", "Byte range offset must be >= 0 and length > 0.")
        if self.requests + 1 > self.limits.max_requests:
            raise HonuaPmtilesError("budget-exceeded", f"Exceeded PMTiles max_requests ({self.limits.max_requests}).")
        if byte_range.length > self.limits.max_range_bytes:
            msg = f"Requested range exceeds max_range_bytes ({self.limits.max_range_bytes})."
            raise HonuaPmtilesError("budget-exceeded", msg)
        if self.bytes_fetched + byte_range.length > self.limits.max_total_bytes:
            msg = f"Request exceeds PMTiles max_total_bytes ({self.limits.max_total_bytes})."
            raise HonuaPmtilesError("budget-exceeded", msg)
        self.requests += 1

    def record_response(self, byte_range: PmtilesByteRange, result: PmtilesRangeResult) -> None:
        received = len(result.content)
        if received > self.limits.max_range_bytes or self.bytes_fetched + received > self.limits.max_total_bytes:
            raise HonuaPmtilesError("budget-exceeded", "Received PMTiles bytes exceeded transfer ceiling.")
        validator = result.etag or result.last_modified
        if self.validator is not None and validator is not None and validator != self.validator:
            raise HonuaPmtilesError("validator-mismatch", "Archive validator changed between PMTiles range requests.")
        if self.validator is None and validator is not None:
            self.validator = validator
        self.bytes_fetched += received
        rec = PmtilesRangeRecord(byte_range.offset, byte_range.length, received, result.content_range, validator)
        self._records.append(rec)

    def add_decompressed(self, size: int) -> None:
        if self.decompressed_bytes + size > self.limits.max_decompressed_bytes:
            raise HonuaPmtilesError("budget-exceeded", "Decompressed PMTiles data exceeded max_decompressed_bytes.")
        self.decompressed_bytes += size

    def snapshot(self) -> PmtilesTransferLedger:
        return PmtilesTransferLedger(self.requests, self.bytes_fetched, self.decompressed_bytes, tuple(self._records))

    def build_tile_result(
        self, header: PmtilesHeader, coords: PmtilesTileCoords, res: PmtilesRangeResult
    ) -> PmtilesTileResult:
        return PmtilesTileResult(
            content=res.content,
            content_type=tile_content_type(header.tile_kind),
            tile_kind=header.tile_kind,
            compression=header.tile_compression,
            coords=coords,
            etag=res.etag,
            transfer=self.snapshot(),
        )
