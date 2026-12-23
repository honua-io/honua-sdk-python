"""Bounded PMTiles v3 archive, HTTP range, and TileJSON clients."""

from __future__ import annotations

from typing import Any

import httpx

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk._http import (
    HTTP_LIBRARY_ERRORS,
    _ensure_same_origin_continuation,
    encode_request_path,
    join_base_path,
    to_http_error,
    to_transport_error,
)
from honua_sdk._stream_bounds import _read_error_body, _read_error_body_async

from ._base import _AsyncProtocol, _SyncProtocol
from ._pmtiles_codec import (
    assemble_archive_metadata,
    build_validated_range_result,
    lookup_directory_entry,
    parse_head_info,
    parse_pmtiles_header,
    parse_tilejson,
    range_headers,
    resolve_pmtiles_target,
    slice_from_prefix,
    tilejson_path,
    validate_range_headers,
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
_HTTP_SUCCESS_MIN = 200
_HTTP_SUCCESS_MAX = 300


def _stream_request_kwargs(client: Any, path: str, byte_range: PmtilesByteRange) -> dict[str, Any]:
    base_url: httpx.URL = client._base_url
    parsed = httpx.URL(path)
    if parsed.is_absolute_url:
        _ensure_same_origin_continuation(parsed, base_url)
        url = parsed
    else:
        url = base_url.copy_with(raw_path=encode_request_path(join_base_path(base_url, path)))
    extensions: dict[str, Any] = {"honua_stream_bounded": True}
    opt_retries = getattr(client, "_options_max_retries", None)
    if opt_retries is not None:
        extensions["honua_max_retries"] = opt_retries
    kwargs: dict[str, Any] = {
        "method": "GET",
        "url": url,
        "headers": range_headers(byte_range),
        "follow_redirects": False,
        "extensions": extensions,
    }
    opt_timeout = getattr(client, "_options_timeout", None)
    if opt_timeout is not None:
        kwargs["timeout"] = httpx.Timeout(opt_timeout)
    return kwargs


def _stream_header_and_cap(
    byte_range: PmtilesByteRange, resp: httpx.Response, budget: TransferBudget
) -> tuple[tuple[int, int, int | None, str, str | None, str | None], int]:
    meta = validate_range_headers(byte_range, resp.status_code, resp.headers)
    start, end = meta[0], meta[1]
    expected = end - start + 1
    remaining = budget.limits.max_total_bytes - budget.bytes_fetched
    if expected > budget.limits.max_range_bytes or expected > remaining:
        raise HonuaPmtilesError("budget-exceeded", "Declared PMTiles range exceeds configured transfer ceiling.")
    return meta, min(expected, budget.limits.max_range_bytes, remaining)


def _append_bounded_chunk(buf: bytearray, chunk: bytes, cap: int) -> None:
    if len(buf) + len(chunk) > cap:
        raise HonuaPmtilesError("budget-exceeded", "Streamed PMTiles range exceeded transfer ceiling.")
    buf.extend(chunk)


def _require_exact_length(content: bytes, expected: int, label: str) -> bytes:
    if len(content) != expected:
        msg = f"PMTiles {label} returned {len(content)} B, expected {expected} B."
        raise HonuaPmtilesError("invalid-response", msg)
    return content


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

    def _stream_range(self, path: str, byte_range: PmtilesByteRange, budget: TransferBudget) -> PmtilesRangeResult:
        http_client = getattr(self.client, "_client", None)
        if not isinstance(http_client, httpx.Client):
            resp = self.client._request("GET", path, headers=range_headers(byte_range))
            return validate_range_response(byte_range, resp)
        try:
            with http_client.stream(**_stream_request_kwargs(self.client, path, byte_range)) as resp:
                if not (_HTTP_SUCCESS_MIN <= resp.status_code < _HTTP_SUCCESS_MAX):
                    _read_error_body(resp)
                    raise to_http_error(resp)
                meta, cap = _stream_header_and_cap(byte_range, resp, budget)
                buf = bytearray()
                for chunk in resp.iter_bytes():
                    _append_bounded_chunk(buf, chunk, cap)
                return build_validated_range_result(meta, bytes(buf))
        except HTTP_LIBRARY_ERRORS as exc:
            raise to_transport_error(exc) from exc

    def _budgeted_range(self, path: str, byte_range: PmtilesByteRange, budget: TransferBudget) -> PmtilesRangeResult:
        budget.reserve_request(byte_range)
        result = self._stream_range(path, byte_range, budget)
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
            raw_meta = _require_exact_length(
                self._budgeted_range(path, meta_range, budget).content, hdr.json_metadata_length, "metadata"
            )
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
                raw_dir = _require_exact_length(
                    self._budgeted_range(path, dir_range, budget).content, dir_range.length, "directory"
                )
            entry = lookup_directory_entry(raw_dir, hdr, (budget, tile_id))
            if entry is None:
                return None
            if entry.run_length > 0:
                tile_range = PmtilesByteRange(hdr.tile_data_offset + entry.offset, entry.length)
                tile_res = self._budgeted_range(path, tile_range, budget)
                _require_exact_length(tile_res.content, entry.length, "tile")
                return budget.build_tile_result(hdr, coords, tile_res)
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

    async def _stream_range(
        self, path: str, byte_range: PmtilesByteRange, budget: TransferBudget
    ) -> PmtilesRangeResult:
        http_client = getattr(self.client, "_client", None)
        if not isinstance(http_client, httpx.AsyncClient):
            resp = await self.client._request("GET", path, headers=range_headers(byte_range))
            return validate_range_response(byte_range, resp)
        try:
            async with http_client.stream(**_stream_request_kwargs(self.client, path, byte_range)) as resp:
                if not (_HTTP_SUCCESS_MIN <= resp.status_code < _HTTP_SUCCESS_MAX):
                    await _read_error_body_async(resp)
                    raise to_http_error(resp)
                meta, cap = _stream_header_and_cap(byte_range, resp, budget)
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    _append_bounded_chunk(buf, chunk, cap)
                return build_validated_range_result(meta, bytes(buf))
        except HTTP_LIBRARY_ERRORS as exc:
            raise to_transport_error(exc) from exc

    async def _budgeted_range(
        self, path: str, byte_range: PmtilesByteRange, budget: TransferBudget
    ) -> PmtilesRangeResult:
        budget.reserve_request(byte_range)
        result = await self._stream_range(path, byte_range, budget)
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
            raw_meta = _require_exact_length(
                (await self._budgeted_range(path, meta_range, budget)).content, hdr.json_metadata_length, "metadata"
            )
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
                raw_dir = _require_exact_length(
                    (await self._budgeted_range(path, dir_range, budget)).content, dir_range.length, "directory"
                )
            entry = lookup_directory_entry(raw_dir, hdr, (budget, tile_id))
            if entry is None:
                return None
            if entry.run_length > 0:
                tile_range = PmtilesByteRange(hdr.tile_data_offset + entry.offset, entry.length)
                tile_res = await self._budgeted_range(path, tile_range, budget)
                _require_exact_length(tile_res.content, entry.length, "tile")
                return budget.build_tile_result(hdr, coords, tile_res)
            dir_range = PmtilesByteRange(hdr.leaf_dirs_offset + entry.offset, entry.length)
        raise HonuaPmtilesError("invalid-archive", "PMTiles directory traversal exceeded maximum leaf depth.")

    async def tilejson(self, layer_id: int | str) -> TileJsonDocument:
        """Fetch a TileJSON 3.0.0 discovery document for a layer or explicit URL."""
        return parse_tilejson(await self._json("GET", tilejson_path(layer_id)))
