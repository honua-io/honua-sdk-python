"""Domain sub-clients (sync & async) for Honua Admin layer publishing and management."""

from __future__ import annotations

import builtins
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import count
from operator import attrgetter
from typing import Any, Unpack

from honua_sdk.http import (
    PagePosition,
    PageReading,
    decode_model_list,
    encode_path_segment,
    walk_pages,
    walk_pages_async,
)

from . import _endpoints
from ._catalog import LayerListQuery, PublishedLayerPage
from ._export_models import LayerExportRequest, LayerExportResult
from ._models import (
    LayerStyleResponse,
    LayerStyleUpdateRequest,
    PublishedLayerSummary,
    PublishLayerRequest,
    TableDiscoveryResponse,
)
from ._subclient_options import (
    AdminCallOptions,
    AdminWriteOptions,
    LayerListOptions,
    LayerToggleOptions,
)
from ._subclient_styles import AdminStylesClient, AsyncAdminStylesClient
from ._transfer_models import TransferPollOptions, TransferRequestOptions
from ._transport import (
    JsonEndpoint,
    SupportsAdminIdempotency,
    SupportsAsyncAdminLayerTransport,
    SupportsSyncAdminLayerTransport,
    dispatch_json_async,
    dispatch_json_sync,
)


def _layer_page_params(query: LayerListQuery | None) -> dict[str, str]:
    selected = query or LayerListQuery()
    return _endpoints.admin_catalog_params(
        page=selected.page,
        page_size=selected.page_size,
        name_query=selected.name_query,
        extra=(("serviceName", selected.service_name),),
    )


def _layer_toggle_params(options: LayerToggleOptions) -> dict[str, str] | None:
    service_name = options.get("service_name")
    return {"serviceName": service_name} if service_name is not None else None


def _parse_layer_list(data: Any) -> builtins.list[PublishedLayerSummary]:
    return decode_model_list(PublishedLayerSummary.from_dict, data)


def _extract_call_options(options: LayerListOptions) -> AdminCallOptions:
    call_options: AdminCallOptions = {}
    if "timeout" in options:
        call_options["timeout"] = options["timeout"]
    if "extra_headers" in options:
        call_options["extra_headers"] = options["extra_headers"]
    return call_options


def _layers_path(conn_id: str) -> str:
    return f"/api/v1/admin/connections/{encode_path_segment(conn_id)}/layers"


def _list_page_spec(
    conn_id: str, query: LayerListQuery | None, options: AdminCallOptions
) -> JsonEndpoint[PublishedLayerPage]:
    return JsonEndpoint(
        "GET",
        _layers_path(conn_id),
        PublishedLayerPage.from_dict,
        params=_layer_page_params(query),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


@dataclass(frozen=True, slots=True)
class _PublishTarget:
    conn_id: str
    request: PublishLayerRequest


@dataclass(frozen=True, slots=True)
class _LayerTarget:
    conn_id: str
    layer_id: int


def _publish_spec(
    transport: SupportsAdminIdempotency,
    target: _PublishTarget,
    options: AdminWriteOptions,
) -> JsonEndpoint[PublishedLayerSummary]:
    return JsonEndpoint(
        "POST",
        _layers_path(target.conn_id),
        PublishedLayerSummary.from_dict,
        json_body=target.request.to_dict(),
        headers=transport._idempotency_headers(options.get("idempotency_key")),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _layer_enabled_spec(
    target: _LayerTarget, body: Mapping[str, bool], options: LayerToggleOptions
) -> JsonEndpoint[PublishedLayerSummary]:
    return JsonEndpoint(
        "PUT",
        f"{_layers_path(target.conn_id)}/{target.layer_id}/enabled",
        PublishedLayerSummary.from_dict,
        json_body=body,
        params=_layer_toggle_params(options),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _service_layers_enabled_spec(
    conn_id: str, body: Mapping[str, bool], options: LayerToggleOptions
) -> JsonEndpoint[builtins.list[PublishedLayerSummary]]:
    return JsonEndpoint(
        "PUT",
        f"{_layers_path(conn_id)}/enabled",
        _parse_layer_list,
        json_body=body,
        params=_layer_toggle_params(options),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _discover_tables_spec(conn_id: str, options: AdminCallOptions) -> JsonEndpoint[TableDiscoveryResponse]:
    return JsonEndpoint(
        "GET",
        f"/api/v1/admin/connections/{encode_path_segment(conn_id)}/tables",
        TableDiscoveryResponse.from_dict,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


class AdminLayersClient:
    """Resource sub-client for Honua Admin layer publishing and management."""

    def __init__(self, client: SupportsSyncAdminLayerTransport) -> None:
        self._client = client

    def list(self, conn_id: str, **options: Unpack[LayerListOptions]) -> list[PublishedLayerSummary]:
        """List published layers for *conn_id*."""
        service_name = options.get("service_name")
        call_options = _extract_call_options(options)
        page_numbers = count(_endpoints.DEFAULT_CATALOG_PAGE)

        def fetch(_: PagePosition) -> PageReading[PublishedLayerPage]:
            query = LayerListQuery(page=next(page_numbers), service_name=service_name)
            page = self.list_page(conn_id, query, **call_options)
            return _endpoints.catalog_page_reading(page, attrgetter("service_name", "storage_layer_id"))

        return [item for page in walk_pages(fetch, _endpoints.CATALOG_WINDOW) for item in page.items]

    def list_page(
        self, conn_id: str, query: LayerListQuery | None = None, **options: Unpack[AdminCallOptions]
    ) -> PublishedLayerPage:
        """List a single catalog page of published layers."""
        return dispatch_json_sync(self._client, _list_page_spec(conn_id, query, options))

    def publish(
        self, conn_id: str, request: PublishLayerRequest, **options: Unpack[AdminWriteOptions]
    ) -> PublishedLayerSummary:
        """Publish a table as a layer on *conn_id*."""
        return dispatch_json_sync(self._client, _publish_spec(self._client, _PublishTarget(conn_id, request), options))

    def enable(
        self, conn_id: str, layer_id: int, **options: Unpack[LayerToggleOptions]
    ) -> PublishedLayerSummary:
        """Enable *layer_id* on *conn_id*."""
        return dispatch_json_sync(
            self._client, _layer_enabled_spec(_LayerTarget(conn_id, layer_id), {"enabled": True}, options)
        )

    def disable(
        self, conn_id: str, layer_id: int, **options: Unpack[LayerToggleOptions]
    ) -> PublishedLayerSummary:
        """Disable *layer_id* on *conn_id*."""
        return dispatch_json_sync(
            self._client, _layer_enabled_spec(_LayerTarget(conn_id, layer_id), {"enabled": False}, options)
        )

    def enable_service(
        self, conn_id: str, **options: Unpack[LayerToggleOptions]
    ) -> builtins.list[PublishedLayerSummary]:
        """Enable all layers in a service on *conn_id*."""
        return dispatch_json_sync(self._client, _service_layers_enabled_spec(conn_id, {"enabled": True}, options))

    def disable_service(
        self, conn_id: str, **options: Unpack[LayerToggleOptions]
    ) -> builtins.list[PublishedLayerSummary]:
        """Disable all layers in a service on *conn_id*."""
        return dispatch_json_sync(self._client, _service_layers_enabled_spec(conn_id, {"enabled": False}, options))

    def discover_tables(self, conn_id: str, **options: Unpack[AdminCallOptions]) -> TableDiscoveryResponse:
        """Discover publishable database tables on *conn_id*."""
        return dispatch_json_sync(self._client, _discover_tables_spec(conn_id, options))

    def get_style(self, layer_id: int, **options: Unpack[AdminCallOptions]) -> LayerStyleResponse:
        """Fetch the style definition attached to *layer_id*."""
        return AdminStylesClient(self._client).get_layer_style(layer_id, **options)

    def update_style(
        self, layer_id: int, request: LayerStyleUpdateRequest, **options: Unpack[AdminWriteOptions]
    ) -> LayerStyleResponse:
        """Update the style definition attached to *layer_id*."""
        return AdminStylesClient(self._client).update_layer_style(layer_id, request, **options)

    def export(
        self,
        request: LayerExportRequest,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> LayerExportResult:
        """Export a published layer via the admin transfer workflow."""
        return self._client.export_layer(request, poll=poll, request_options=request_options)


class AsyncAdminLayersClient:
    """Async resource sub-client for Honua Admin layer publishing and management."""

    def __init__(self, client: SupportsAsyncAdminLayerTransport) -> None:
        self._client = client

    async def list(self, conn_id: str, **options: Unpack[LayerListOptions]) -> list[PublishedLayerSummary]:
        """List published layers for *conn_id*."""
        service_name = options.get("service_name")
        call_options = _extract_call_options(options)
        page_numbers = count(_endpoints.DEFAULT_CATALOG_PAGE)

        async def fetch(_: PagePosition) -> PageReading[PublishedLayerPage]:
            query = LayerListQuery(page=next(page_numbers), service_name=service_name)
            page = await self.list_page(conn_id, query, **call_options)
            return _endpoints.catalog_page_reading(page, attrgetter("service_name", "storage_layer_id"))

        return [item async for page in walk_pages_async(fetch, _endpoints.CATALOG_WINDOW) for item in page.items]

    async def list_page(
        self, conn_id: str, query: LayerListQuery | None = None, **options: Unpack[AdminCallOptions]
    ) -> PublishedLayerPage:
        """List a single catalog page of published layers."""
        return await dispatch_json_async(self._client, _list_page_spec(conn_id, query, options))

    async def publish(
        self, conn_id: str, request: PublishLayerRequest, **options: Unpack[AdminWriteOptions]
    ) -> PublishedLayerSummary:
        """Publish a table as a layer on *conn_id*."""
        return await dispatch_json_async(
            self._client, _publish_spec(self._client, _PublishTarget(conn_id, request), options)
        )

    async def enable(
        self, conn_id: str, layer_id: int, **options: Unpack[LayerToggleOptions]
    ) -> PublishedLayerSummary:
        """Enable *layer_id* on *conn_id*."""
        return await dispatch_json_async(
            self._client, _layer_enabled_spec(_LayerTarget(conn_id, layer_id), {"enabled": True}, options)
        )

    async def disable(
        self, conn_id: str, layer_id: int, **options: Unpack[LayerToggleOptions]
    ) -> PublishedLayerSummary:
        """Disable *layer_id* on *conn_id*."""
        return await dispatch_json_async(
            self._client, _layer_enabled_spec(_LayerTarget(conn_id, layer_id), {"enabled": False}, options)
        )

    async def enable_service(
        self, conn_id: str, **options: Unpack[LayerToggleOptions]
    ) -> builtins.list[PublishedLayerSummary]:
        """Enable all layers in a service on *conn_id*."""
        return await dispatch_json_async(
            self._client, _service_layers_enabled_spec(conn_id, {"enabled": True}, options)
        )

    async def disable_service(
        self, conn_id: str, **options: Unpack[LayerToggleOptions]
    ) -> builtins.list[PublishedLayerSummary]:
        """Disable all layers in a service on *conn_id*."""
        return await dispatch_json_async(
            self._client, _service_layers_enabled_spec(conn_id, {"enabled": False}, options)
        )

    async def discover_tables(self, conn_id: str, **options: Unpack[AdminCallOptions]) -> TableDiscoveryResponse:
        """Discover publishable database tables on *conn_id*."""
        return await dispatch_json_async(self._client, _discover_tables_spec(conn_id, options))

    async def get_style(self, layer_id: int, **options: Unpack[AdminCallOptions]) -> LayerStyleResponse:
        """Fetch the style definition attached to *layer_id*."""
        return await AsyncAdminStylesClient(self._client).get_layer_style(layer_id, **options)

    async def update_style(
        self, layer_id: int, request: LayerStyleUpdateRequest, **options: Unpack[AdminWriteOptions]
    ) -> LayerStyleResponse:
        """Update the style definition attached to *layer_id*."""
        return await AsyncAdminStylesClient(self._client).update_layer_style(layer_id, request, **options)

    async def export(
        self,
        request: LayerExportRequest,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> LayerExportResult:
        """Export a published layer via the admin transfer workflow."""
        return await self._client.export_layer(request, poll=poll, request_options=request_options)
