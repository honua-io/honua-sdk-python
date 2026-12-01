"""Narrow sync/async transport protocols shared by Honua Admin domain sub-clients."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, TypedDict, Unpack

import httpx

from . import _endpoints
from ._export_models import LayerExportRequest, LayerExportResult
from ._subclient_options import FolderCallOptions
from ._transfer_models import TransferPollOptions, TransferRequestOptions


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


class SupportsSyncAdminTransport(Protocol):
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

    def _idempotency_headers(
        self,
        idempotency_key: str | None,
        extra: Mapping[str, str] | None = None,
    ) -> dict[str, str] | None: ...


class SupportsAsyncAdminTransport(Protocol):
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

    def _idempotency_headers(
        self,
        idempotency_key: str | None,
        extra: Mapping[str, str] | None = None,
    ) -> dict[str, str] | None: ...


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


@dataclass(frozen=True, slots=True)
class CatalogRequest:
    """Descriptor for a catalog-snapshot admin HTTP call."""

    method: str
    path: str
    if_match: str | None = None
    json_body: Any | None = None


def catalog_request_sync(
    transport: SupportsSyncAdminTransport,
    request: CatalogRequest,
    options: FolderCallOptions,
) -> tuple[Any, str | None]:
    """Send a catalog-snapshot request and return ``(unwrapped_payload, etag)``."""
    namespace = options.get("namespace")
    response = transport._request(
        request.method,
        request.path,
        json_body=request.json_body,
        headers={"If-Match": request.if_match} if request.if_match is not None else None,
        params={"namespace": namespace} if namespace is not None else None,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )
    return _endpoints.unwrap_envelope(response), response.headers.get("ETag")


async def catalog_request_async(
    transport: SupportsAsyncAdminTransport,
    request: CatalogRequest,
    options: FolderCallOptions,
) -> tuple[Any, str | None]:
    """Send an async catalog-snapshot request and return ``(unwrapped_payload, etag)``."""
    namespace = options.get("namespace")
    response = await transport._request(
        request.method,
        request.path,
        json_body=request.json_body,
        headers={"If-Match": request.if_match} if request.if_match is not None else None,
        params={"namespace": namespace} if namespace is not None else None,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )
    return _endpoints.unwrap_envelope(response), response.headers.get("ETag")


def json_object(response: httpx.Response) -> dict[str, Any]:
    """Parse an unenveloped OGC JSON response body as an object."""
    if not response.content:
        return {}
    payload = response.json()
    if isinstance(payload, dict):
        return payload
    return {}
