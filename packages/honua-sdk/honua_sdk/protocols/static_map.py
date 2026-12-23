"""Static map image URL builder and bounded fetch clients for Honua Server."""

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
from honua_sdk._stream_bounds import (
    _read_bounded,
    _read_bounded_async,
    _read_error_body,
    _read_error_body_async,
    resolve_client_request_url,
)

from ._base import _AsyncProtocol, _per_call_kwargs, _SyncProtocol
from ._static_map_models import (
    DEFAULT_STATIC_MAP_MAX_BYTES,
    HonuaStaticMapError,
    StaticMapBbox,
    StaticMapCenter,
    StaticMapDpi,
    StaticMapFetchOptions,
    StaticMapFormat,
    StaticMapImage,
    StaticMapMarker,
    StaticMapPath,
    StaticMapRequest,
    build_static_map_request,
    validate_max_bytes,
)

__all__ = [
    "DEFAULT_STATIC_MAP_MAX_BYTES",
    "AsyncStaticMapClient",
    "HonuaStaticMapError",
    "StaticMapBbox",
    "StaticMapCenter",
    "StaticMapClient",
    "StaticMapDpi",
    "StaticMapFetchOptions",
    "StaticMapFormat",
    "StaticMapImage",
    "StaticMapMarker",
    "StaticMapPath",
    "StaticMapRequest",
]


def _resolve_url(base_url: httpx.URL, request: StaticMapRequest) -> str:
    path, params = build_static_map_request(request)
    url = resolve_client_request_url(base_url, path)
    if params:
        url = url.copy_with(params=params)
    return str(url)


def _resolve_budget(default_max_bytes: int, options: StaticMapFetchOptions | None) -> int:
    if options is None or options.max_bytes is None:
        return default_max_bytes
    return validate_max_bytes(options.max_bytes)


def _build_image(response: httpx.Response, body: bytes) -> StaticMapImage:
    check_content(response, body)
    return StaticMapImage(
        content=body,
        content_type=response.headers.get("content-type"),
        url=str(response.url),
        etag=response.headers.get("etag"),
        cache_control=response.headers.get("cache-control"),
        status_code=response.status_code,
    )


# gen_sync: begin StaticMapClient from AsyncStaticMapClient
# AUTO-GENERATED from AsyncStaticMapClient by scripts/gen_sync.py — do not edit by hand.
class StaticMapClient(_SyncProtocol):
    """Synchronous Honua static map URL builder and bounded image client."""

    def __init__(
        self,
        client: SupportsSyncRequest,
        *,
        max_bytes: int = DEFAULT_STATIC_MAP_MAX_BYTES,
    ) -> None:
        super().__init__(client)
        self.max_bytes = validate_max_bytes(max_bytes)

    def url(self, request: StaticMapRequest) -> str:
        """Build the static map image request URL without issuing an HTTP call."""
        return _resolve_url(self.client._base_url, request)

    def fetch(
        self,
        request: StaticMapRequest,
        options: StaticMapFetchOptions | None = None,
    ) -> StaticMapImage:
        """Fetch a rendered static map image within the configured byte budget."""
        budget = _resolve_budget(self.max_bytes, options)
        path, params = build_static_map_request(request)
        call_kwargs = _per_call_kwargs(
            timeout=options.timeout if options is not None else None,
            extra_headers=options.extra_headers if options is not None else None,
        )
        if isinstance(self.client, SupportsSyncStream):
            with self.client.stream_request(
                "GET",
                path,
                params=params or None,
                extensions={"honua_stream_bounded": True},
                **call_kwargs,
            ) as response:
                if not response.is_success:
                    _read_error_body(response)
                    raise to_http_error(response)
                body = _read_bounded(response, budget)
                return _build_image(response, body)
        response = self.client._request("GET", path, params=params or None, **call_kwargs)
        body = _read_bounded(response, budget)
        return _build_image(response, body)
# gen_sync: end StaticMapClient


class AsyncStaticMapClient(_AsyncProtocol):
    """Asynchronous Honua static map URL builder and bounded image client."""

    def __init__(
        self,
        client: SupportsAsyncRequest,
        *,
        max_bytes: int = DEFAULT_STATIC_MAP_MAX_BYTES,
    ) -> None:
        super().__init__(client)
        self.max_bytes = validate_max_bytes(max_bytes)

    def url(self, request: StaticMapRequest) -> str:
        """Build the static map image request URL without issuing an HTTP call."""
        return _resolve_url(self.client._base_url, request)

    async def fetch(
        self,
        request: StaticMapRequest,
        options: StaticMapFetchOptions | None = None,
    ) -> StaticMapImage:
        """Fetch a rendered static map image within the configured byte budget."""
        budget = _resolve_budget(self.max_bytes, options)
        path, params = build_static_map_request(request)
        call_kwargs = _per_call_kwargs(
            timeout=options.timeout if options is not None else None,
            extra_headers=options.extra_headers if options is not None else None,
        )
        if isinstance(self.client, SupportsAsyncStream):
            async with self.client.stream_request(
                "GET",
                path,
                params=params or None,
                extensions={"honua_stream_bounded": True},
                **call_kwargs,
            ) as response:
                if not response.is_success:
                    await _read_error_body_async(response)
                    raise to_http_error(response)
                body = await _read_bounded_async(response, budget)
                return _build_image(response, body)
        response = await self.client._request("GET", path, params=params or None, **call_kwargs)
        body = await _read_bounded_async(response, budget)
        return _build_image(response, body)
