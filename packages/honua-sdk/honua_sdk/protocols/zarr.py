"""Data-plane Zarr datacube tile, array metadata, and bounded chunk clients."""

from __future__ import annotations

from typing import Any, Literal

import httpx

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk._http import (
    _ensure_same_origin_continuation,
    _to_http_error,
    _to_transport_error,
    encode_request_path,
    join_base_path,
)
from honua_sdk._stream_bounds import _read_error_body, _read_error_body_async
from honua_sdk.errors import HonuaHttpError

from ._base import _AsyncProtocol, _SyncProtocol
from ._zarr_codec import (
    HTTP_NOT_FOUND,
    build_array_subpath,
    build_chunk_key,
    build_chunk_result,
    build_tile_path,
    enforce_byte_limit,
    metadata_candidates,
    normalize_client_options,
    parse_array_metadata,
    parse_json_bytes,
    parse_tile_response,
    require_positive_int,
    validate_content_length,
)
from ._zarr_models import (
    DEFAULT_ZARR_CHUNK_BYTES,
    DEFAULT_ZARR_METADATA_BYTES,
    DEFAULT_ZARR_TILE_BYTES,
    HonuaZarrError,
    ZarrArrayMetadata,
    ZarrChunkData,
    ZarrChunkRequest,
    ZarrClientOptions,
    ZarrMaturityAssessment,
    ZarrMaturityFailure,
    ZarrMaturityFailureCode,
    ZarrReadinessOptions,
    ZarrStorageProvider,
    ZarrStoreRegistration,
    ZarrTileRequest,
    ZarrTileResult,
    ZarrVariableMetadata,
    assert_registration_ready,
    assess_registration,
    decode_zarr_chunk_numpy,
)
from ._zarr_store import (
    HonuaZarrStore,
    open_zarr_dataset,
    open_zarr_dataset_async,
)

__all__ = [
    "DEFAULT_ZARR_CHUNK_BYTES",
    "DEFAULT_ZARR_METADATA_BYTES",
    "DEFAULT_ZARR_TILE_BYTES",
    "AsyncZarrClient",
    "HonuaZarrError",
    "HonuaZarrStore",
    "ZarrArrayMetadata",
    "ZarrChunkData",
    "ZarrChunkRequest",
    "ZarrClient",
    "ZarrClientOptions",
    "ZarrMaturityAssessment",
    "ZarrMaturityFailure",
    "ZarrMaturityFailureCode",
    "ZarrReadinessOptions",
    "ZarrStorageProvider",
    "ZarrStoreRegistration",
    "ZarrTileRequest",
    "ZarrTileResult",
    "ZarrVariableMetadata",
    "decode_zarr_chunk_numpy",
]

_HTTP_SUCCESS_MIN = 200
_HTTP_SUCCESS_MAX = 300


def _zarr_stream_kwargs(client: Any, path: str, accept: str) -> dict[str, Any]:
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
        "headers": {"Accept": accept},
        "follow_redirects": False,
        "extensions": extensions,
    }
    opt_timeout = getattr(client, "_options_timeout", None)
    if opt_timeout is not None:
        kwargs["timeout"] = httpx.Timeout(opt_timeout)
    return kwargs


def _stream_meta(resp: httpx.Response, limit: int) -> tuple[int, dict[str, str], str]:
    validate_content_length(resp.headers.get("content-length"), limit)
    return resp.status_code, {k.lower(): v for k, v in resp.headers.items()}, str(resp.url)


def _append_bounded_zarr(buf: bytearray, chunk: bytes, limit: int) -> None:
    if len(buf) + len(chunk) > limit:
        msg = f"Zarr response exceeded {limit}-byte limit."
        raise HonuaZarrError("response-too-large", msg, {"limit": limit, "received": len(buf) + len(chunk)})
    buf.extend(chunk)


class ZarrClient(_SyncProtocol):
    """Synchronous data-plane Zarr datacube tile, metadata, and chunk client.

    Control-plane store registration (``/api/v1/admin/zarr-stores``) lives in
    ``honua-admin`` (``honua_admin.raw``).
    """

    def __init__(self, client: SupportsSyncRequest, options: ZarrClientOptions | None = None) -> None:
        super().__init__(client)
        self.options = normalize_client_options(options)

    def _stream_get(self, path: str, accept: str, limit: int) -> tuple[int, dict[str, str], bytes, str]:
        http_client = getattr(self.client, "_client", None)
        if not isinstance(http_client, httpx.Client):
            resp = self.client._request("GET", path, headers={"Accept": accept})
            body = enforce_byte_limit(resp.content, resp.headers.get("content-length"), limit)
            return resp.status_code, {k.lower(): v for k, v in resp.headers.items()}, body, str(resp.url)
        try:
            with http_client.stream(**_zarr_stream_kwargs(self.client, path, accept)) as resp:
                if not (_HTTP_SUCCESS_MIN <= resp.status_code < _HTTP_SUCCESS_MAX):
                    _read_error_body(resp)
                    raise _to_http_error(resp)
                status, hdrs, url = _stream_meta(resp, limit)
                buf = bytearray()
                for chunk in resp.iter_bytes():
                    _append_bounded_zarr(buf, chunk, limit)
                return status, hdrs, bytes(buf), url
        except httpx.HTTPError as exc:
            raise _to_transport_error(exc) from exc

    def assess(self, registration: ZarrStoreRegistration, options: ZarrReadinessOptions) -> ZarrMaturityAssessment:
        """Evaluate whether scanned store metadata is ready for datacube tile serving."""
        return assess_registration(registration, options)

    def assert_tile_ready(self, registration: ZarrStoreRegistration, options: ZarrReadinessOptions) -> None:
        """Raise :class:`HonuaZarrError` if scanned store metadata cannot serve tiles."""
        assert_registration_ready(registration, options)

    def tile_url(self, request: ZarrTileRequest) -> str:
        """Build the datacube tile request URL without issuing an HTTP call."""
        path = build_tile_path(self.options.datacube_base_path, request)
        return f"{str(self.client._base_url).rstrip('/')}{path}"

    def tile(self, request: ZarrTileRequest) -> ZarrTileResult:
        """Fetch one bounded PNG datacube tile (200) or empty non-intersecting result (204)."""
        path = build_tile_path(self.options.datacube_base_path, request)
        raw_limit = (
            self.options.max_tile_response_bytes
            if request.max_response_bytes is None
            else request.max_response_bytes
        )
        limit = require_positive_int(raw_limit, "max_response_bytes")
        status, hdrs, content, url = self._stream_get(path, "image/png", limit)
        body, ctype, code = parse_tile_response(status, hdrs, content)
        return ZarrTileResult(content=body, content_type=ctype, status_code=code, request_url=url)

    def read_array_metadata(
        self, store_path: str, array_path: str = "", zarr_format: Literal[2, 3] | None = None
    ) -> ZarrArrayMetadata:
        """Read Zarr v3 ``zarr.json`` or v2 ``.zarray`` metadata from a store path."""
        candidates = metadata_candidates(zarr_format)
        limit = self.options.max_metadata_response_bytes
        for idx, leaf in enumerate(candidates):
            try:
                _, _, content, _ = self._stream_get(
                    build_array_subpath(store_path, array_path, leaf), "application/json", limit
                )
            except HonuaHttpError as exc:
                if exc.status_code == HTTP_NOT_FOUND and idx + 1 < len(candidates):
                    continue
                raise
            raw = parse_json_bytes(content, limit)
            if not isinstance(raw, dict):
                raise HonuaZarrError("invalid-response", f"Expected JSON object in {leaf}.")
            return parse_array_metadata(raw)
        raise HonuaZarrError("invalid-response", "No Zarr array metadata document was found.")

    def read_chunk(self, store_path: str, chunk: ZarrChunkRequest) -> ZarrChunkData:
        """Read one bounded Zarr array chunk and decompress known codecs."""
        path = build_array_subpath(store_path, chunk.array_path, build_chunk_key(chunk))
        raw_limit = (
            self.options.max_chunk_response_bytes
            if chunk.max_response_bytes is None
            else chunk.max_response_bytes
        )
        limit = require_positive_int(raw_limit, "max_response_bytes")
        _, _, raw_bytes, url = self._stream_get(path, "application/octet-stream", limit)
        return build_chunk_result(chunk, (raw_bytes, limit), url)

    def to_xarray(self, store_path: str, *, group: str | None = None, **kwargs: Any) -> Any:
        """Open a consolidated Honua Zarr store as an ``xarray.Dataset`` (``consolidated=False`` unsupported)."""
        store = HonuaZarrStore(self, store_path)
        return open_zarr_dataset(store, group=group, open_kwargs=kwargs)


class AsyncZarrClient(_AsyncProtocol):
    """Asynchronous data-plane Zarr datacube tile, metadata, and chunk client.

    Control-plane store registration (``/api/v1/admin/zarr-stores``) lives in
    ``honua-admin`` (``honua_admin.raw``).
    """

    def __init__(self, client: SupportsAsyncRequest, options: ZarrClientOptions | None = None) -> None:
        super().__init__(client)
        self.options = normalize_client_options(options)

    async def _stream_get(self, path: str, accept: str, limit: int) -> tuple[int, dict[str, str], bytes, str]:
        http_client = getattr(self.client, "_client", None)
        if not isinstance(http_client, httpx.AsyncClient):
            resp = await self.client._request("GET", path, headers={"Accept": accept})
            body = enforce_byte_limit(resp.content, resp.headers.get("content-length"), limit)
            return resp.status_code, {k.lower(): v for k, v in resp.headers.items()}, body, str(resp.url)
        try:
            async with http_client.stream(**_zarr_stream_kwargs(self.client, path, accept)) as resp:
                if not (_HTTP_SUCCESS_MIN <= resp.status_code < _HTTP_SUCCESS_MAX):
                    await _read_error_body_async(resp)
                    raise _to_http_error(resp)
                status, hdrs, url = _stream_meta(resp, limit)
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    _append_bounded_zarr(buf, chunk, limit)
                return status, hdrs, bytes(buf), url
        except httpx.HTTPError as exc:
            raise _to_transport_error(exc) from exc

    def assess(self, registration: ZarrStoreRegistration, options: ZarrReadinessOptions) -> ZarrMaturityAssessment:
        """Evaluate whether scanned store metadata is ready for datacube tile serving."""
        return assess_registration(registration, options)

    def assert_tile_ready(self, registration: ZarrStoreRegistration, options: ZarrReadinessOptions) -> None:
        """Raise :class:`HonuaZarrError` if scanned store metadata cannot serve tiles."""
        assert_registration_ready(registration, options)

    def tile_url(self, request: ZarrTileRequest) -> str:
        """Build the datacube tile request URL without issuing an HTTP call."""
        path = build_tile_path(self.options.datacube_base_path, request)
        return f"{str(self.client._base_url).rstrip('/')}{path}"

    async def tile(self, request: ZarrTileRequest) -> ZarrTileResult:
        """Fetch one bounded PNG datacube tile (200) or empty non-intersecting result (204)."""
        path = build_tile_path(self.options.datacube_base_path, request)
        raw_limit = (
            self.options.max_tile_response_bytes
            if request.max_response_bytes is None
            else request.max_response_bytes
        )
        limit = require_positive_int(raw_limit, "max_response_bytes")
        status, hdrs, content, url = await self._stream_get(path, "image/png", limit)
        body, ctype, code = parse_tile_response(status, hdrs, content)
        return ZarrTileResult(content=body, content_type=ctype, status_code=code, request_url=url)

    async def read_array_metadata(
        self, store_path: str, array_path: str = "", zarr_format: Literal[2, 3] | None = None
    ) -> ZarrArrayMetadata:
        """Read Zarr v3 ``zarr.json`` or v2 ``.zarray`` metadata from a store path."""
        candidates = metadata_candidates(zarr_format)
        limit = self.options.max_metadata_response_bytes
        for idx, leaf in enumerate(candidates):
            try:
                _, _, content, _ = await self._stream_get(
                    build_array_subpath(store_path, array_path, leaf), "application/json", limit
                )
            except HonuaHttpError as exc:
                if exc.status_code == HTTP_NOT_FOUND and idx + 1 < len(candidates):
                    continue
                raise
            raw = parse_json_bytes(content, limit)
            if not isinstance(raw, dict):
                raise HonuaZarrError("invalid-response", f"Expected JSON object in {leaf}.")
            return parse_array_metadata(raw)
        raise HonuaZarrError("invalid-response", "No Zarr array metadata document was found.")

    async def read_chunk(self, store_path: str, chunk: ZarrChunkRequest) -> ZarrChunkData:
        """Read one bounded Zarr array chunk and decompress known codecs."""
        path = build_array_subpath(store_path, chunk.array_path, build_chunk_key(chunk))
        raw_limit = (
            self.options.max_chunk_response_bytes
            if chunk.max_response_bytes is None
            else chunk.max_response_bytes
        )
        limit = require_positive_int(raw_limit, "max_response_bytes")
        _, _, raw_bytes, url = await self._stream_get(path, "application/octet-stream", limit)
        return build_chunk_result(chunk, (raw_bytes, limit), url)

    async def to_xarray(self, store_path: str, *, group: str | None = None, **kwargs: Any) -> Any:
        """Open a consolidated Honua Zarr store as an ``xarray.Dataset`` (``consolidated=False`` unsupported)."""
        store = HonuaZarrStore(self, store_path)
        return await open_zarr_dataset_async(store, group=group, open_kwargs=kwargs)
