"""Bounded PMTiles v3 archive, HTTP range, and TileJSON clients."""

from __future__ import annotations

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest

from ._base import _AsyncProtocol, _SyncProtocol
from ._pmtiles_codec import (
    assemble_archive_metadata,
    lookup_directory_entry,
    parse_head_info,
    parse_pmtiles_header,
    parse_tilejson,
    range_headers,
    resolve_pmtiles_target,
    slice_from_prefix,
    tilejson_path,
    validate_range_response,
    zxy_to_tile_id,
)
from ._pmtiles_models import (
    DEFAULT_PMTILES_MAX_DECOMPRESSED_BYTES,
    DEFAULT_PMTILES_MAX_RANGE_BYTES,
    DEFAULT_PMTILES_MAX_REQUESTS,
    DEFAULT_PMTILES_MAX_TOTAL_BYTES,
    PMTILES_CONTENT_TYPE,
    PMTILES_HEADER_SIZE,
    PMTILES_INITIAL_READ_BYTES,
    HonuaPmtilesError,
    PmtilesArchiveMetadata,
    PmtilesByteRange,
    PmtilesCompression,
    PmtilesHeader,
    PmtilesHeadInfo,
    PmtilesLimits,
    PmtilesRangeRecord,
    PmtilesRangeResult,
    PmtilesTileCoords,
    PmtilesTileKind,
    PmtilesTileResult,
    PmtilesTransferLedger,
    PmtilesVectorLayerInfo,
    TileJsonDocument,
    TransferBudget,
    normalize_limits,
)

__all__ = [
    "DEFAULT_PMTILES_MAX_DECOMPRESSED_BYTES",
    "DEFAULT_PMTILES_MAX_RANGE_BYTES",
    "DEFAULT_PMTILES_MAX_REQUESTS",
    "DEFAULT_PMTILES_MAX_TOTAL_BYTES",
    "PMTILES_CONTENT_TYPE",
    "PMTILES_HEADER_SIZE",
    "PMTILES_INITIAL_READ_BYTES",
    "AsyncPmtilesClient",
    "HonuaPmtilesError",
    "PmtilesArchiveMetadata",
    "PmtilesByteRange",
    "PmtilesClient",
    "PmtilesCompression",
    "PmtilesHeadInfo",
    "PmtilesHeader",
    "PmtilesLimits",
    "PmtilesRangeRecord",
    "PmtilesRangeResult",
    "PmtilesTileCoords",
    "PmtilesTileKind",
    "PmtilesTileResult",
    "PmtilesTransferLedger",
    "PmtilesVectorLayerInfo",
    "TileJsonDocument",
]

_MAX_LEAF_DEPTH = 3


class PmtilesClient(_SyncProtocol):
    """Synchronous bounded PMTiles v3 and TileJSON client."""

    def __init__(self, client: SupportsSyncRequest, limits: PmtilesLimits | None = None) -> None:
        super().__init__(client)
        self.limits = normalize_limits(limits)

    def artifact_url(self, artifact_id: str) -> str:
        """Resolve a PMTiles artifact id or path against the client base URL."""
        path = resolve_pmtiles_target(artifact_id)
        if path.startswith(("http://", "https://")):
            return path
        return f"{str(self.client._base_url).rstrip('/')}{path}"

    def head(self, target: str) -> PmtilesHeadInfo:
        """Issue an HTTP ``HEAD`` probe to inspect archive size and validators."""
        resp = self.client._request("HEAD", resolve_pmtiles_target(target))
        return parse_head_info(str(resp.url), resp.headers)

    def _budgeted_range(self, path: str, byte_range: PmtilesByteRange, budget: TransferBudget) -> PmtilesRangeResult:
        budget.reserve_request(byte_range)
        resp = self.client._request("GET", path, headers=range_headers(byte_range))
        result = validate_range_response(byte_range, resp)
        budget.record_response(byte_range, result)
        return result

    def fetch_range(
        self, target: str, byte_range: PmtilesByteRange, limits: PmtilesLimits | None = None
    ) -> PmtilesRangeResult:
        """Fetch and validate one bounded HTTP 206 byte range."""
        budget = TransferBudget(limits or self.limits)
        return self._budgeted_range(resolve_pmtiles_target(target), byte_range, budget)

    def header(self, target: str, limits: PmtilesLimits | None = None) -> PmtilesHeader:
        """Fetch the PMTiles v3 archive header via a bounded range read."""
        initial = self.fetch_range(target, PmtilesByteRange(0, PMTILES_HEADER_SIZE), limits)
        return parse_pmtiles_header(initial.content)

    def describe(self, target: str, limits: PmtilesLimits | None = None) -> PmtilesArchiveMetadata:
        """Read PMTiles v3 header and JSON metadata within strict transfer ceilings."""
        path, budget = resolve_pmtiles_target(target), TransferBudget(limits or self.limits)
        prefix_len = min(PMTILES_INITIAL_READ_BYTES, budget.limits.max_range_bytes)
        initial = self._budgeted_range(path, PmtilesByteRange(0, prefix_len), budget)
        hdr = parse_pmtiles_header(initial.content)
        meta_range = PmtilesByteRange(hdr.json_metadata_offset, hdr.json_metadata_length)
        raw_meta = slice_from_prefix(initial.content, meta_range) if hdr.json_metadata_length > 0 else b""
        if raw_meta is None:
            raw_meta = self._budgeted_range(path, meta_range, budget).content
        return assemble_archive_metadata(self.artifact_url(target), hdr, (raw_meta, budget))

    def tile(
        self, target: str, coords: PmtilesTileCoords, limits: PmtilesLimits | None = None
    ) -> PmtilesTileResult | None:
        """Resolve and fetch one tile from a PMTiles v3 archive via bounded range reads."""
        tile_id, path = zxy_to_tile_id(coords), resolve_pmtiles_target(target)
        budget = TransferBudget(limits or self.limits)
        prefix_len = min(PMTILES_INITIAL_READ_BYTES, budget.limits.max_range_bytes)
        initial = self._budgeted_range(path, PmtilesByteRange(0, prefix_len), budget)
        hdr = parse_pmtiles_header(initial.content)
        dir_range = PmtilesByteRange(hdr.root_dir_offset, hdr.root_dir_length)
        for _ in range(_MAX_LEAF_DEPTH + 1):
            raw_dir = slice_from_prefix(initial.content, dir_range)
            if raw_dir is None:
                raw_dir = self._budgeted_range(path, dir_range, budget).content
            entry = lookup_directory_entry(raw_dir, hdr, (budget, tile_id))
            if entry is None:
                return None
            if entry.run_length > 0:
                tile_range = PmtilesByteRange(hdr.tile_data_offset + entry.offset, entry.length)
                return budget.build_tile_result(hdr, coords, self._budgeted_range(path, tile_range, budget))
            dir_range = PmtilesByteRange(hdr.leaf_dirs_offset + entry.offset, entry.length)
        raise HonuaPmtilesError("invalid-archive", "PMTiles directory traversal exceeded maximum leaf depth.")

    def tilejson(self, layer_id: int | str) -> TileJsonDocument:
        """Fetch a TileJSON 3.0.0 discovery document for a layer or explicit URL."""
        return parse_tilejson(self._json("GET", tilejson_path(layer_id)))


class AsyncPmtilesClient(_AsyncProtocol):
    """Asynchronous bounded PMTiles v3 and TileJSON client."""

    def __init__(self, client: SupportsAsyncRequest, limits: PmtilesLimits | None = None) -> None:
        super().__init__(client)
        self.limits = normalize_limits(limits)

    def artifact_url(self, artifact_id: str) -> str:
        """Resolve a PMTiles artifact id or path against the client base URL."""
        path = resolve_pmtiles_target(artifact_id)
        if path.startswith(("http://", "https://")):
            return path
        return f"{str(self.client._base_url).rstrip('/')}{path}"

    async def head(self, target: str) -> PmtilesHeadInfo:
        """Issue an HTTP ``HEAD`` probe to inspect archive size and validators."""
        resp = await self.client._request("HEAD", resolve_pmtiles_target(target))
        return parse_head_info(str(resp.url), resp.headers)

    async def _budgeted_range(
        self, path: str, byte_range: PmtilesByteRange, budget: TransferBudget
    ) -> PmtilesRangeResult:
        budget.reserve_request(byte_range)
        resp = await self.client._request("GET", path, headers=range_headers(byte_range))
        result = validate_range_response(byte_range, resp)
        budget.record_response(byte_range, result)
        return result

    async def fetch_range(
        self, target: str, byte_range: PmtilesByteRange, limits: PmtilesLimits | None = None
    ) -> PmtilesRangeResult:
        """Fetch and validate one bounded HTTP 206 byte range."""
        budget = TransferBudget(limits or self.limits)
        return await self._budgeted_range(resolve_pmtiles_target(target), byte_range, budget)

    async def header(self, target: str, limits: PmtilesLimits | None = None) -> PmtilesHeader:
        """Fetch the PMTiles v3 archive header via a bounded range read."""
        initial = await self.fetch_range(target, PmtilesByteRange(0, PMTILES_HEADER_SIZE), limits)
        return parse_pmtiles_header(initial.content)

    async def describe(self, target: str, limits: PmtilesLimits | None = None) -> PmtilesArchiveMetadata:
        """Read PMTiles v3 header and JSON metadata within strict transfer ceilings."""
        path, budget = resolve_pmtiles_target(target), TransferBudget(limits or self.limits)
        prefix_len = min(PMTILES_INITIAL_READ_BYTES, budget.limits.max_range_bytes)
        initial = await self._budgeted_range(path, PmtilesByteRange(0, prefix_len), budget)
        hdr = parse_pmtiles_header(initial.content)
        meta_range = PmtilesByteRange(hdr.json_metadata_offset, hdr.json_metadata_length)
        raw_meta = slice_from_prefix(initial.content, meta_range) if hdr.json_metadata_length > 0 else b""
        if raw_meta is None:
            raw_meta = (await self._budgeted_range(path, meta_range, budget)).content
        return assemble_archive_metadata(self.artifact_url(target), hdr, (raw_meta, budget))

    async def tile(
        self, target: str, coords: PmtilesTileCoords, limits: PmtilesLimits | None = None
    ) -> PmtilesTileResult | None:
        """Resolve and fetch one tile from a PMTiles v3 archive via bounded range reads."""
        tile_id, path = zxy_to_tile_id(coords), resolve_pmtiles_target(target)
        budget = TransferBudget(limits or self.limits)
        prefix_len = min(PMTILES_INITIAL_READ_BYTES, budget.limits.max_range_bytes)
        initial = await self._budgeted_range(path, PmtilesByteRange(0, prefix_len), budget)
        hdr = parse_pmtiles_header(initial.content)
        dir_range = PmtilesByteRange(hdr.root_dir_offset, hdr.root_dir_length)
        for _ in range(_MAX_LEAF_DEPTH + 1):
            raw_dir = slice_from_prefix(initial.content, dir_range)
            if raw_dir is None:
                raw_dir = (await self._budgeted_range(path, dir_range, budget)).content
            entry = lookup_directory_entry(raw_dir, hdr, (budget, tile_id))
            if entry is None:
                return None
            if entry.run_length > 0:
                tile_range = PmtilesByteRange(hdr.tile_data_offset + entry.offset, entry.length)
                return budget.build_tile_result(hdr, coords, await self._budgeted_range(path, tile_range, budget))
            dir_range = PmtilesByteRange(hdr.leaf_dirs_offset + entry.offset, entry.length)
        raise HonuaPmtilesError("invalid-archive", "PMTiles directory traversal exceeded maximum leaf depth.")

    async def tilejson(self, layer_id: int | str) -> TileJsonDocument:
        """Fetch a TileJSON 3.0.0 discovery document for a layer or explicit URL."""
        return parse_tilejson(await self._json("GET", tilejson_path(layer_id)))
