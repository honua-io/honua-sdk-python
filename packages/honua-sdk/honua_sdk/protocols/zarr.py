"""Data-plane Zarr datacube tile client and client-side tile-readiness assessment."""

from __future__ import annotations

import httpx

from honua_sdk._client_protocol import (
    SupportsAsyncRequest,
    SupportsAsyncStream,
    SupportsSyncRequest,
    SupportsSyncStream,
)
from honua_sdk._http import to_http_error
from honua_sdk._responses import check_content
from honua_sdk._stream_bounds import _read_error_body, _read_error_body_async

from ._base import _AsyncProtocol, _SyncProtocol
from ._zarr_codec import (
    build_tile_path,
    enforce_byte_limit,
    normalize_client_options,
    parse_tile_response,
    require_positive_int,
    validate_content_length,
)
from ._zarr_models import (
    DEFAULT_ZARR_TILE_BYTES,
    HonuaZarrError,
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
)

__all__ = [
    "DEFAULT_ZARR_TILE_BYTES",
    "AsyncZarrClient",
    "HonuaZarrError",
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
]

_HTTP_SUCCESS_MIN = 200
_HTTP_SUCCESS_MAX = 300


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
        if not isinstance(self.client, SupportsSyncStream):
            resp = self.client._request("GET", path, headers={"Accept": accept})
            body = enforce_byte_limit(resp.content, resp.headers.get("content-length"), limit)
            check_content(resp, body)
            return resp.status_code, {k.lower(): v for k, v in resp.headers.items()}, body, str(resp.url)
        with self.client.stream_request(
            "GET",
            path,
            headers={"Accept": accept},
            follow_redirects=False,
            extensions={"honua_stream_bounded": True},
        ) as resp:
            if not (_HTTP_SUCCESS_MIN <= resp.status_code < _HTTP_SUCCESS_MAX):
                _read_error_body(resp)
                raise to_http_error(resp)
            status, hdrs, url = _stream_meta(resp, limit)
            buf = bytearray()
            for chunk in resp.iter_bytes():
                _append_bounded_zarr(buf, chunk, limit)
            check_content(resp, bytes(buf))
            return status, hdrs, bytes(buf), url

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

class AsyncZarrClient(_AsyncProtocol):
    """Asynchronous data-plane Zarr datacube tile, metadata, and chunk client.

    Control-plane store registration (``/api/v1/admin/zarr-stores``) lives in
    ``honua-admin`` (``honua_admin.raw``).
    """

    def __init__(self, client: SupportsAsyncRequest, options: ZarrClientOptions | None = None) -> None:
        super().__init__(client)
        self.options = normalize_client_options(options)

    async def _stream_get(self, path: str, accept: str, limit: int) -> tuple[int, dict[str, str], bytes, str]:
        if not isinstance(self.client, SupportsAsyncStream):
            resp = await self.client._request("GET", path, headers={"Accept": accept})
            body = enforce_byte_limit(resp.content, resp.headers.get("content-length"), limit)
            check_content(resp, body)
            return resp.status_code, {k.lower(): v for k, v in resp.headers.items()}, body, str(resp.url)
        async with self.client.stream_request(
            "GET",
            path,
            headers={"Accept": accept},
            follow_redirects=False,
            extensions={"honua_stream_bounded": True},
        ) as resp:
            if not (_HTTP_SUCCESS_MIN <= resp.status_code < _HTTP_SUCCESS_MAX):
                await _read_error_body_async(resp)
                raise to_http_error(resp)
            status, hdrs, url = _stream_meta(resp, limit)
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                _append_bounded_zarr(buf, chunk, limit)
            check_content(resp, bytes(buf))
            return status, hdrs, bytes(buf), url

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



