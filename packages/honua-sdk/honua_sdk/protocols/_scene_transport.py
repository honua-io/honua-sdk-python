"""Shared transport unwrapping, response sanitization, and public endpoint fetch helpers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import urljoin

import httpx

from honua_sdk._async_retry import AsyncNonClosingTransport
from honua_sdk._client_protocol import SupportsAsyncStream, SupportsSyncStream
from honua_sdk._http import HTTP_LIBRARY_ERRORS, sticky_timeout, to_http_error, to_transport_error
from honua_sdk._redaction import redact_document, redact_text, text_leaf_masker
from honua_sdk._retry import NonClosingTransport
from honua_sdk._stream_bounds import (
    _read_bounded,
    _read_bounded_async,
    _read_error_body,
    _read_error_body_async,
)
from honua_sdk.errors import (
    HonuaAuthError,
    HonuaError,
    HonuaHttpError,
    HonuaRateLimitError,
    HonuaTimeoutError,
    HonuaTransportError,
)

from ._base import BinaryResponse, JsonObject, _per_call_kwargs
from ._scene_contracts import DEFAULT_MAX_SCENE_ASSET_BYTES
from ._scene_package_walk import PackageWalk
from ._scene_scope import (
    canonicalize_scene_request_url,
    canonicalize_scene_url,
    has_url_userinfo,
    sanitize_scene_headers,
    strip_credential_query_params,
)

REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
HTTP_SUCCESS_MIN = 200
HTTP_SUCCESS_MAX = 300
HTTP_SEE_OTHER = 303


def _unwrap_sync_transport(host_client: Any) -> httpx.BaseTransport:
    init_transport = getattr(host_client, "_init_transport", None)
    if isinstance(init_transport, httpx.BaseTransport):
        return NonClosingTransport(init_transport)
    raw_client = getattr(host_client, "_client", None)
    raw_transport = getattr(raw_client, "_transport", None)
    if isinstance(raw_transport, httpx.BaseTransport):
        wrapped = getattr(raw_transport, "_wrapped", raw_transport)
        return NonClosingTransport(wrapped if isinstance(wrapped, httpx.BaseTransport) else raw_transport)
    return httpx.HTTPTransport()


def _unwrap_async_transport(host_client: Any) -> httpx.AsyncBaseTransport:
    init_transport = getattr(host_client, "_init_transport", None)
    if isinstance(init_transport, httpx.AsyncBaseTransport):
        return AsyncNonClosingTransport(init_transport)
    raw_client = getattr(host_client, "_client", None)
    raw_transport = getattr(raw_client, "_transport", None)
    if isinstance(raw_transport, httpx.AsyncBaseTransport):
        wrapped = getattr(raw_transport, "_wrapped", raw_transport)
        return AsyncNonClosingTransport(wrapped if isinstance(wrapped, httpx.AsyncBaseTransport) else raw_transport)
    return httpx.AsyncHTTPTransport()


def _client_timeout(host_client: Any) -> Any:
    """Return the timeout of *host_client*: its ``with_options`` override, or else that of the HTTP client it uses."""
    http_client = getattr(host_client, "_client", None)
    is_overridden = getattr(host_client, "_options_timeout", None) is not None
    if is_overridden or not isinstance(http_client, httpx.Client | httpx.AsyncClient):
        return sticky_timeout(host_client)
    return http_client.timeout


def scene_asset_client(host_client: Any) -> httpx.Client:
    """Return a client for scene assets with the timeout of *host_client* and none of its credentials."""
    return httpx.Client(
        transport=_unwrap_sync_transport(host_client),
        timeout=_client_timeout(host_client),
        follow_redirects=False,
    )


def async_scene_asset_client(host_client: Any) -> httpx.AsyncClient:
    """Return a client for scene assets with the timeout of *host_client* and none of its credentials."""
    return httpx.AsyncClient(
        transport=_unwrap_async_transport(host_client),
        timeout=_client_timeout(host_client),
        follow_redirects=False,
    )


def request_timeout(timeout: float | httpx.Timeout | None) -> Any:
    """Return the *timeout* of one request, where ``None`` stands for the one of the HTTP client."""
    return httpx.USE_CLIENT_DEFAULT if timeout is None else timeout


def read_asset_sync(client: Any, path: str, walk: PackageWalk, **per_call: Any) -> bytes:
    """Read one asset of a package, and stop when it is larger than what *walk* still allows."""
    call_kwargs = _per_call_kwargs(**per_call)
    if walk.remaining_bytes is None or not isinstance(client, SupportsSyncStream):
        return bytes(client._request("GET", path, **call_kwargs).content)
    with client.stream_request("GET", path, extensions={"honua_stream_bounded": True}, **call_kwargs) as response:
        if not response.is_success:
            _read_error_body(response)
            raise to_http_error(response)
        try:
            return _read_bounded(response, walk.remaining_bytes)
        except HonuaError as error:
            raise walk.too_large() from error


async def read_asset_async(client: Any, path: str, walk: PackageWalk, **per_call: Any) -> bytes:
    """Async twin of :func:`read_asset_sync`."""
    call_kwargs = _per_call_kwargs(**per_call)
    if walk.remaining_bytes is None or not isinstance(client, SupportsAsyncStream):
        return bytes((await client._request("GET", path, **call_kwargs)).content)
    stream = client.stream_request("GET", path, extensions={"honua_stream_bounded": True}, **call_kwargs)
    async with stream as response:
        if not response.is_success:
            await _read_error_body_async(response)
            raise to_http_error(response)
        try:
            return await _read_bounded_async(response, walk.remaining_bytes)
        except HonuaError as error:
            raise walk.too_large() from error


def _send_session_request_sync(
    http_client: httpx.Client,
    request: httpx.Request,
    *,
    max_bytes: int = DEFAULT_MAX_SCENE_ASSET_BYTES,
) -> httpx.Response:
    if http_client.is_closed:
        raise RuntimeError("Cannot send a request, as the client has been closed.")
    transport = http_client._transport_for_url(request.url)
    response = transport.handle_request(request)
    response.request = request
    response.default_encoding = http_client._default_encoding
    try:
        if HTTP_SUCCESS_MIN <= response.status_code < HTTP_SUCCESS_MAX:
            _read_bounded(response, max_bytes)
        else:
            _read_error_body(response)
    finally:
        response.close()
    return response


async def _send_session_request_async(
    http_client: httpx.AsyncClient,
    request: httpx.Request,
    *,
    max_bytes: int = DEFAULT_MAX_SCENE_ASSET_BYTES,
) -> httpx.Response:
    if http_client.is_closed:
        raise RuntimeError("Cannot send a request, as the client has been closed.")
    transport = http_client._transport_for_url(request.url)
    response = await transport.handle_async_request(request)
    response.request = request
    response.default_encoding = http_client._default_encoding
    try:
        if HTTP_SUCCESS_MIN <= response.status_code < HTTP_SUCCESS_MAX:
            await _read_bounded_async(response, max_bytes)
        else:
            await _read_error_body_async(response)
    finally:
        await response.aclose()
    return response


def _sanitize_http_error(response: httpx.Response, secret: str, extra_headers: tuple[str, ...]) -> HonuaHttpError:
    base = to_http_error(response)
    message = redact_text(base.message, (secret,))
    body = redact_document(base.body, text_leaf_masker((secret,))).value
    headers = sanitize_scene_headers(base.headers, extra_headers)
    if isinstance(base, HonuaAuthError):
        return HonuaAuthError(
            base.status_code,
            message,
            body=body,
            request_id=base.request_id,
            headers=headers,
            error_code=base.error_code,
        )
    if isinstance(base, HonuaRateLimitError):
        return HonuaRateLimitError(
            base.status_code,
            message,
            body=body,
            retry_after=base.retry_after,
            request_id=base.request_id,
            headers=headers,
            error_code=base.error_code,
        )
    return HonuaHttpError(
        base.status_code,
        message,
        body=body,
        request_id=base.request_id,
        headers=headers,
        error_code=base.error_code,
    )


def _sanitize_transport_error(exc: Exception, secret: str) -> HonuaTransportError:
    mapped = to_transport_error(exc)
    redacted_msg = redact_text(str(mapped), (secret,))
    clean_exc = type(mapped)(redacted_msg)
    clean_exc.cause_type = mapped.cause_type
    clean_exc.url = redact_text(mapped.url, (secret,)) if mapped.url is not None else None
    if isinstance(clean_exc, HonuaTimeoutError) and isinstance(mapped, HonuaTimeoutError):
        clean_exc.request_path = redact_text(mapped.request_path, (secret,)) if mapped.request_path else None
        clean_exc.limit_seconds = mapped.limit_seconds
        clean_exc.attempts = mapped.attempts
    return clean_exc


def _sanitize_binary_response(response: httpx.Response, extra_headers: tuple[str, ...]) -> BinaryResponse:
    safe_headers = sanitize_scene_headers(response.headers, extra_headers)
    return BinaryResponse(
        content=response.content,
        content_type=safe_headers.get("content-type"),
        cache_control=safe_headers.get("cache-control"),
        etag=safe_headers.get("etag"),
        last_modified=safe_headers.get("last-modified"),
        expires=safe_headers.get("expires"),
        headers=safe_headers,
        status_code=response.status_code,
    )


def _next_redirect_step(
    current_url: str,
    response: httpx.Response,
    query_names: tuple[str, ...],
) -> tuple[str, str | None]:
    location = response.headers.get("location")
    if not location:
        return current_url, None
    clean_base = strip_credential_query_params(current_url, query_names)
    return urljoin(clean_base, location.strip()), location


def _parse_json_document(content: bytes, error_cls: type[HonuaError]) -> JsonObject:
    try:
        parsed = json.loads(content.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise error_cls("Scene JSON document was malformed.") from exc
    if not isinstance(parsed, dict):
        raise error_cls("Scene JSON document did not contain an object.")
    return parsed


def _prepare_public_fetch(url: str, config: Mapping[str, Any]) -> tuple[str, str, dict[str, str], int]:
    error_cls: type[HonuaError] = config["error_cls"]
    opts = config["fetch_options"]
    if has_url_userinfo(url):
        raise error_cls("Refusing scene asset URL containing user-info credentials.")
    canonical_url = canonicalize_scene_request_url(url)
    if canonical_url is None:
        raise error_cls("Invalid or unsafe scene asset URL.")
    return (
        opts.method.strip().upper(),
        canonical_url,
        sanitize_scene_headers(opts.headers or {}),
        max(0, opts.max_redirects) + 1,
    )


def _evaluate_public_hop(
    current: tuple[str, str],
    response: httpx.Response,
    error_cls: type[HonuaError],
) -> tuple[tuple[str, str] | None, BinaryResponse | None]:
    if response.status_code in REDIRECT_STATUS_CODES:
        method, current_url = current
        next_url, location = _next_redirect_step(current_url, response, ())
        if location is None or has_url_userinfo(next_url):
            raise error_cls("Invalid or unsafe scene asset redirect target.")
        current_canonical = canonicalize_scene_url(current_url)
        next_canonical = canonicalize_scene_url(next_url)
        canonical_next_url = canonicalize_scene_request_url(next_url)
        if next_canonical is None or canonical_next_url is None:
            raise error_cls("Invalid or unsafe scene asset redirect target.")
        if current_canonical is not None and current_canonical.scheme == "https" and next_canonical.scheme != "https":
            raise error_cls("Refusing scene asset redirect that downgrades HTTPS to HTTP.")
        next_method = "GET" if response.status_code == HTTP_SEE_OTHER and method != "HEAD" else method
        return (next_method, canonical_next_url), None
    if not HTTP_SUCCESS_MIN <= response.status_code < HTTP_SUCCESS_MAX:
        raise to_http_error(response)
    return None, _sanitize_binary_response(response, ())


def _fetch_public_endpoint_sync(host_client: Any, url: str, config: Mapping[str, Any]) -> BinaryResponse:
    error_cls: type[HonuaError] = config["error_cls"]
    opts = config["fetch_options"]
    method, current_url, safe_headers, max_hops = _prepare_public_fetch(url, config)
    with scene_asset_client(host_client) as http_client:
        for _ in range(max_hops):
            try:
                request = http_client.build_request(
                    method, current_url, headers=safe_headers, timeout=request_timeout(opts.timeout)
                )
                response = _send_session_request_sync(http_client, request, max_bytes=opts.max_response_bytes)
            except HTTP_LIBRARY_ERRORS as exc:
                raise to_transport_error(exc) from exc
            redirect, result = _evaluate_public_hop((method, current_url), response, error_cls)
            if result is not None:
                return result
            if redirect is None:
                break
            method, current_url = redirect
    raise error_cls("Scene asset request exceeded maximum redirects.")


async def _fetch_public_endpoint_async(host_client: Any, url: str, config: Mapping[str, Any]) -> BinaryResponse:
    error_cls: type[HonuaError] = config["error_cls"]
    opts = config["fetch_options"]
    method, current_url, safe_headers, max_hops = _prepare_public_fetch(url, config)
    async with async_scene_asset_client(host_client) as http_client:
        for _ in range(max_hops):
            try:
                request = http_client.build_request(
                    method, current_url, headers=safe_headers, timeout=request_timeout(opts.timeout)
                )
                response = await _send_session_request_async(http_client, request, max_bytes=opts.max_response_bytes)
            except HTTP_LIBRARY_ERRORS as exc:
                raise to_transport_error(exc) from exc
            redirect, result = _evaluate_public_hop((method, current_url), response, error_cls)
            if result is not None:
                return result
            if redirect is None:
                break
            method, current_url = redirect
    raise error_cls("Scene asset request exceeded maximum redirects.")
