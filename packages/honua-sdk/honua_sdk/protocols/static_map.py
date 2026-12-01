"""Static map image URL builder and bounded fetch clients for Honua Server."""

from __future__ import annotations

from typing import Any

import httpx

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk._http import _to_http_error, _to_transport_error
from honua_sdk._stream_bounds import (
    _read_bounded,
    _read_bounded_async,
    _read_error_body,
    _read_error_body_async,
    build_client_request_kwargs,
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


def _stream_kwargs(
    client: Any,
    request: StaticMapRequest,
    options: StaticMapFetchOptions | None,
) -> dict[str, Any]:
    path, params = build_static_map_request(request)
    opts: dict[str, Any] = {"params": params or None}
    if options is not None:
        if options.extra_headers is not None:
            opts["headers"] = dict(options.extra_headers)
        if options.timeout is not None:
            opts["timeout"] = options.timeout
    kwargs = build_client_request_kwargs(client, ("GET", path), opts)
    extensions = dict(kwargs.get("extensions") or {})
    extensions["honua_stream_bounded"] = True
    kwargs["extensions"] = extensions
    return kwargs


def _build_image(response: httpx.Response, body: bytes) -> StaticMapImage:
    return StaticMapImage(
        content=body,
        content_type=response.headers.get("content-type"),
        url=str(response.url),
        etag=response.headers.get("etag"),
        cache_control=response.headers.get("cache-control"),
        status_code=response.status_code,
    )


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
        http_client = getattr(self.client, "_client", None)
        if isinstance(http_client, httpx.Client):
            kwargs = _stream_kwargs(self.client, request, options)
            try:
                with http_client.stream(**kwargs) as response:
                    if not response.is_success:
                        _read_error_body(response)
                        raise _to_http_error(response)
                    body = _read_bounded(response, budget)
                    return _build_image(response, body)
            except httpx.HTTPError as exc:
                raise _to_transport_error(exc) from exc
        path, params = build_static_map_request(request)
        call_kwargs = _per_call_kwargs(
            timeout=options.timeout if options is not None else None,
            extra_headers=options.extra_headers if options is not None else None,
        )
        response = self.client._request("GET", path, params=params or None, **call_kwargs)
        body = _read_bounded(response, budget)
        return _build_image(response, body)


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
        http_client = getattr(self.client, "_client", None)
        if isinstance(http_client, httpx.AsyncClient):
            kwargs = _stream_kwargs(self.client, request, options)
            try:
                async with http_client.stream(**kwargs) as response:
                    if not response.is_success:
                        await _read_error_body_async(response)
                        raise _to_http_error(response)
                    body = await _read_bounded_async(response, budget)
                    return _build_image(response, body)
            except httpx.HTTPError as exc:
                raise _to_transport_error(exc) from exc
        path, params = build_static_map_request(request)
        call_kwargs = _per_call_kwargs(
            timeout=options.timeout if options is not None else None,
            extra_headers=options.extra_headers if options is not None else None,
        )
        response = await self.client._request("GET", path, params=params or None, **call_kwargs)
        body = await _read_bounded_async(response, budget)
        return _build_image(response, body)
