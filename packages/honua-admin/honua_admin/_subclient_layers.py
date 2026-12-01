"""Domain sub-clients (sync & async) for Honua Admin layer publishing and management."""

from __future__ import annotations

import builtins
from collections.abc import Mapping
from typing import Any, Unpack

from honua_sdk.http import encode_path_segment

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
from ._transport import SupportsAsyncAdminLayerTransport, SupportsSyncAdminLayerTransport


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
    if not isinstance(data, list):
        return []
    return [PublishedLayerSummary.from_dict(item) for item in data]


def _extract_call_options(options: LayerListOptions) -> AdminCallOptions:
    call_options: AdminCallOptions = {}
    if "timeout" in options:
        call_options["timeout"] = options["timeout"]
    if "extra_headers" in options:
        call_options["extra_headers"] = options["extra_headers"]
    return call_options


def _layers_path(conn_id: str) -> str:
    return f"/api/v1/admin/connections/{encode_path_segment(conn_id)}/layers"


class AdminLayersClient:
    """Resource sub-client for Honua Admin layer publishing and management."""

    def __init__(self, client: SupportsSyncAdminLayerTransport) -> None:
        self._client = client

    def list(self, conn_id: str, **options: Unpack[LayerListOptions]) -> list[PublishedLayerSummary]:
        """List published layers for *conn_id*."""
        service_name = options.get("service_name")
        call_options = _extract_call_options(options)
        collected: list[PublishedLayerSummary] = []
        page_number = _endpoints.DEFAULT_CATALOG_PAGE
        while True:
            page = self.list_page(conn_id, LayerListQuery(page=page_number, service_name=service_name), **call_options)
            advanced = _endpoints._advance_catalog_page(collected, page)
            if advanced is None:
                return collected
            page_number = advanced

    def list_page(
        self, conn_id: str, query: LayerListQuery | None = None, **options: Unpack[AdminCallOptions]
    ) -> PublishedLayerPage:
        """List a single catalog page of published layers."""
        data = self._client._request_json(
            "GET",
            _layers_path(conn_id),
            params=_layer_page_params(query),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return PublishedLayerPage.from_dict(data)

    def publish(
        self, conn_id: str, request: PublishLayerRequest, **options: Unpack[AdminWriteOptions]
    ) -> PublishedLayerSummary:
        """Publish a table as a layer on *conn_id*."""
        data = self._client._request_json(
            "POST",
            _layers_path(conn_id),
            json_body=request.to_dict(),
            headers=self._client._idempotency_headers(options.get("idempotency_key")),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return PublishedLayerSummary.from_dict(data)

    def _put_layer_enabled(
        self, target: tuple[str, int], body: Mapping[str, bool], options: LayerToggleOptions
    ) -> PublishedLayerSummary:
        conn_id, layer_id = target
        data = self._client._request_json(
            "PUT",
            f"{_layers_path(conn_id)}/{layer_id}/enabled",
            json_body=body,
            params=_layer_toggle_params(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return PublishedLayerSummary.from_dict(data)

    def enable(
        self, conn_id: str, layer_id: int, **options: Unpack[LayerToggleOptions]
    ) -> PublishedLayerSummary:
        """Enable *layer_id* on *conn_id*."""
        return self._put_layer_enabled((conn_id, layer_id), {"enabled": True}, options)

    def disable(
        self, conn_id: str, layer_id: int, **options: Unpack[LayerToggleOptions]
    ) -> PublishedLayerSummary:
        """Disable *layer_id* on *conn_id*."""
        return self._put_layer_enabled((conn_id, layer_id), {"enabled": False}, options)

    def _put_service_layers_enabled(
        self, conn_id: str, body: Mapping[str, bool], options: LayerToggleOptions
    ) -> builtins.list[PublishedLayerSummary]:
        data = self._client._request_json(
            "PUT",
            f"{_layers_path(conn_id)}/enabled",
            json_body=body,
            params=_layer_toggle_params(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return _parse_layer_list(data)

    def enable_service(
        self, conn_id: str, **options: Unpack[LayerToggleOptions]
    ) -> builtins.list[PublishedLayerSummary]:
        """Enable all layers in a service on *conn_id*."""
        return self._put_service_layers_enabled(conn_id, {"enabled": True}, options)

    def disable_service(
        self, conn_id: str, **options: Unpack[LayerToggleOptions]
    ) -> builtins.list[PublishedLayerSummary]:
        """Disable all layers in a service on *conn_id*."""
        return self._put_service_layers_enabled(conn_id, {"enabled": False}, options)

    def discover_tables(self, conn_id: str, **options: Unpack[AdminCallOptions]) -> TableDiscoveryResponse:
        """Discover publishable database tables on *conn_id*."""
        data = self._client._request_json(
            "GET",
            f"/api/v1/admin/connections/{encode_path_segment(conn_id)}/tables",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return TableDiscoveryResponse.from_dict(data)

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
        collected: list[PublishedLayerSummary] = []
        page_number = _endpoints.DEFAULT_CATALOG_PAGE
        while True:
            page = await self.list_page(
                conn_id, LayerListQuery(page=page_number, service_name=service_name), **call_options
            )
            advanced = _endpoints._advance_catalog_page(collected, page)
            if advanced is None:
                return collected
            page_number = advanced

    async def list_page(
        self, conn_id: str, query: LayerListQuery | None = None, **options: Unpack[AdminCallOptions]
    ) -> PublishedLayerPage:
        """List a single catalog page of published layers."""
        data = await self._client._request_json(
            "GET",
            _layers_path(conn_id),
            params=_layer_page_params(query),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return PublishedLayerPage.from_dict(data)

    async def publish(
        self, conn_id: str, request: PublishLayerRequest, **options: Unpack[AdminWriteOptions]
    ) -> PublishedLayerSummary:
        """Publish a table as a layer on *conn_id*."""
        data = await self._client._request_json(
            "POST",
            _layers_path(conn_id),
            json_body=request.to_dict(),
            headers=self._client._idempotency_headers(options.get("idempotency_key")),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return PublishedLayerSummary.from_dict(data)

    async def _put_layer_enabled(
        self, target: tuple[str, int], body: Mapping[str, bool], options: LayerToggleOptions
    ) -> PublishedLayerSummary:
        conn_id, layer_id = target
        data = await self._client._request_json(
            "PUT",
            f"{_layers_path(conn_id)}/{layer_id}/enabled",
            json_body=body,
            params=_layer_toggle_params(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return PublishedLayerSummary.from_dict(data)

    async def enable(
        self, conn_id: str, layer_id: int, **options: Unpack[LayerToggleOptions]
    ) -> PublishedLayerSummary:
        """Enable *layer_id* on *conn_id*."""
        return await self._put_layer_enabled((conn_id, layer_id), {"enabled": True}, options)

    async def disable(
        self, conn_id: str, layer_id: int, **options: Unpack[LayerToggleOptions]
    ) -> PublishedLayerSummary:
        """Disable *layer_id* on *conn_id*."""
        return await self._put_layer_enabled((conn_id, layer_id), {"enabled": False}, options)

    async def _put_service_layers_enabled(
        self, conn_id: str, body: Mapping[str, bool], options: LayerToggleOptions
    ) -> builtins.list[PublishedLayerSummary]:
        data = await self._client._request_json(
            "PUT",
            f"{_layers_path(conn_id)}/enabled",
            json_body=body,
            params=_layer_toggle_params(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return _parse_layer_list(data)

    async def enable_service(
        self, conn_id: str, **options: Unpack[LayerToggleOptions]
    ) -> builtins.list[PublishedLayerSummary]:
        """Enable all layers in a service on *conn_id*."""
        return await self._put_service_layers_enabled(conn_id, {"enabled": True}, options)

    async def disable_service(
        self, conn_id: str, **options: Unpack[LayerToggleOptions]
    ) -> builtins.list[PublishedLayerSummary]:
        """Disable all layers in a service on *conn_id*."""
        return await self._put_service_layers_enabled(conn_id, {"enabled": False}, options)

    async def discover_tables(self, conn_id: str, **options: Unpack[AdminCallOptions]) -> TableDiscoveryResponse:
        """Discover publishable database tables on *conn_id*."""
        data = await self._client._request_json(
            "GET",
            f"/api/v1/admin/connections/{encode_path_segment(conn_id)}/tables",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return TableDiscoveryResponse.from_dict(data)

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
