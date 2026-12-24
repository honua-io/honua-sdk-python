"""Narrow sync/async transport protocols and Sans-I/O dispatchers for Honua Admin sub-clients."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypedDict, TypeVar, Unpack

import httpx
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.http import decode_model, parse_json_response_body

from . import _endpoints
from ._export_models import LayerExportRequest, LayerExportResult
from ._subclient_options import FolderCallOptions
from ._transfer_models import TransferPollOptions, TransferRequestOptions

_T = TypeVar("_T")


class _AdminJsonRequestOptions(TypedDict, total=False):
    params: Mapping[str, Any] | None
    json_body: Any | None
    headers: dict[str, str] | None
    timeout: float | httpx.Timeout | None
    extra_headers: Mapping[str, str] | None
    idempotency_key: str | None


class _AdminRequestOptions(_AdminJsonRequestOptions, total=False):
    files: Mapping[str, tuple[str, bytes, str]] | None
    data: Mapping[str, str] | None


class SupportsAdminIdempotency(Protocol):
    """Idempotency-header helper shared by sync and async admin transports."""

    def _idempotency_headers(
        self,
        idempotency_key: str | None,
        extra: Mapping[str, str] | None = None,
    ) -> dict[str, str] | None: ...


class SupportsSyncAdminTransport(SupportsAdminIdempotency, Protocol):
    """Minimal synchronous HTTP transport contract required by admin sub-clients."""

    def _request(
        self,
        method: str,
        path: str,
        **options: Unpack[_AdminRequestOptions],
    ) -> httpx.Response: ...

    def _request_json(
        self,
        method: str,
        path: str,
        **options: Unpack[_AdminJsonRequestOptions],
    ) -> Any: ...


class SupportsAsyncAdminTransport(SupportsAdminIdempotency, Protocol):
    """Minimal asynchronous HTTP transport contract required by admin sub-clients."""

    async def _request(
        self,
        method: str,
        path: str,
        **options: Unpack[_AdminRequestOptions],
    ) -> httpx.Response: ...

    async def _request_json(
        self,
        method: str,
        path: str,
        **options: Unpack[_AdminJsonRequestOptions],
    ) -> Any: ...


class SupportsSyncAdminLayerTransport(SupportsSyncAdminTransport, Protocol):
    """Synchronous admin transport extended with layer transfer export support."""

    def export_layer(
        self,
        request: LayerExportRequest,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> LayerExportResult: ...


class SupportsAsyncAdminLayerTransport(SupportsAsyncAdminTransport, Protocol):
    """Asynchronous admin transport extended with layer transfer export support."""

    async def export_layer(
        self,
        request: LayerExportRequest,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> LayerExportResult: ...


@print_without_credentials
@dataclass(frozen=True, slots=True)
class JsonEndpoint(Generic[_T]):
    """Single-source-of-truth specification for an enveloped admin JSON endpoint."""

    method: str
    path: str
    parse: Callable[[Any], _T]
    params: Mapping[str, Any] | None = None
    json_body: Any | None = None
    headers: dict[str, str] | None = None
    timeout: float | httpx.Timeout | None = None
    extra_headers: Mapping[str, str] | None = None
    idempotency_key: str | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class RawEndpoint(Generic[_T]):
    """Single-source-of-truth specification for a raw-response admin endpoint."""

    method: str
    path: str
    parse: Callable[[httpx.Response], _T]
    params: Mapping[str, Any] | None = None
    json_body: Any | None = None
    headers: dict[str, str] | None = None
    timeout: float | httpx.Timeout | None = None
    extra_headers: Mapping[str, str] | None = None
    idempotency_key: str | None = None


def dispatch_json_sync(transport: SupportsSyncAdminTransport, endpoint: JsonEndpoint[_T]) -> _T:
    """Execute a :class:`JsonEndpoint` synchronously and parse its unwrapped JSON payload."""
    data = transport._request_json(
        endpoint.method,
        endpoint.path,
        params=endpoint.params,
        json_body=endpoint.json_body,
        headers=endpoint.headers,
        timeout=endpoint.timeout,
        extra_headers=endpoint.extra_headers,
        idempotency_key=endpoint.idempotency_key,
    )
    return decode_model(endpoint.parse, data)


async def dispatch_json_async(transport: SupportsAsyncAdminTransport, endpoint: JsonEndpoint[_T]) -> _T:
    """Execute a :class:`JsonEndpoint` asynchronously and parse its unwrapped JSON payload."""
    data = await transport._request_json(
        endpoint.method,
        endpoint.path,
        params=endpoint.params,
        json_body=endpoint.json_body,
        headers=endpoint.headers,
        timeout=endpoint.timeout,
        extra_headers=endpoint.extra_headers,
        idempotency_key=endpoint.idempotency_key,
    )
    return decode_model(endpoint.parse, data)


def dispatch_raw_sync(transport: SupportsSyncAdminTransport, endpoint: RawEndpoint[_T]) -> _T:
    """Execute a :class:`RawEndpoint` synchronously and parse the raw HTTP response."""
    response = transport._request(
        endpoint.method,
        endpoint.path,
        params=endpoint.params,
        json_body=endpoint.json_body,
        headers=endpoint.headers,
        timeout=endpoint.timeout,
        extra_headers=endpoint.extra_headers,
        idempotency_key=endpoint.idempotency_key,
    )
    return endpoint.parse(response)


async def dispatch_raw_async(transport: SupportsAsyncAdminTransport, endpoint: RawEndpoint[_T]) -> _T:
    """Execute a :class:`RawEndpoint` asynchronously and parse the raw HTTP response."""
    response = await transport._request(
        endpoint.method,
        endpoint.path,
        params=endpoint.params,
        json_body=endpoint.json_body,
        headers=endpoint.headers,
        timeout=endpoint.timeout,
        extra_headers=endpoint.extra_headers,
        idempotency_key=endpoint.idempotency_key,
    )
    return endpoint.parse(response)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class CatalogRequest:
    """Descriptor for a catalog-snapshot admin HTTP call."""

    method: str
    path: str
    if_match: str | None = None
    json_body: Any | None = None


def build_catalog_endpoint(
    request: CatalogRequest,
    options: FolderCallOptions,
    parse: Callable[[Any, str | None], _T],
) -> RawEndpoint[_T]:
    """Build a :class:`RawEndpoint` for a catalog-snapshot call returning ``(payload, etag)``."""
    namespace = options.get("namespace")
    return RawEndpoint(
        method=request.method,
        path=request.path,
        json_body=request.json_body,
        headers={"If-Match": request.if_match} if request.if_match is not None else None,
        params={"namespace": namespace} if namespace is not None else None,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        parse=lambda response: decode_model(
            lambda payload: parse(payload, response.headers.get("ETag")), _endpoints.unwrap_envelope(response)
        ),
    )


def json_object(response: httpx.Response) -> dict[str, Any]:
    """Parse an unenveloped OGC JSON response body as an object."""
    return parse_json_response_body(response)
