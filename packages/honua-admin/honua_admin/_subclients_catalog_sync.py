"""catalog sub-clients (services, layers, folders) for Honua Admin."""
# AUTO-GENERATED from packages/honua-admin/honua_admin/_subclients_catalog_async.py
# by scripts/gen_sync.py — do not edit by hand.
# Edit the async source-of-truth and run `python scripts/gen_sync.py`.

from __future__ import annotations

import builtins
from typing import TYPE_CHECKING, Unpack

from ._catalog import LayerListQuery, PublishedLayerPage, ServiceListPage, ServiceListQuery
from ._export_models import LayerExportRequest, LayerExportResult
from ._models import (
    Folder,
    LayerStyleResponse,
    LayerStyleUpdateRequest,
    PublishedLayerSummary,
    PublishLayerRequest,
    ServiceSettingsResponse,
    ServiceSummary,
    TableDiscoveryResponse,
)
from ._subclient_options import (
    AccessPolicyUpdateOptions,
    AdminCallOptions,
    AdminWriteOptions,
    FolderCallOptions,
    FolderCreateOptions,
    FolderMoveOptions,
    FolderUpdateOptions,
    LayerListOptions,
    LayerToggleOptions,
    MapServerSettingsUpdateOptions,
)
from ._transfer_models import TransferPollOptions, TransferRequestOptions

if TYPE_CHECKING:
    from ._client import HonuaAdminClient


class AdminServicesClient:
    """Async resource sub-client for Honua Admin service management."""

    def __init__(self, client: HonuaAdminClient) -> None:
        self._client = client

    def list(self, **options: Unpack[AdminCallOptions]) -> list[ServiceSummary]:
        """List all published services."""
        return self._client.list_services(**options)

    def list_page(
        self,
        query: ServiceListQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> ServiceListPage:
        """List a single catalog page of services."""
        return self._client.list_services_page(query, **options)

    def get_settings(
        self,
        name: str,
        **options: Unpack[AdminCallOptions],
    ) -> ServiceSettingsResponse:
        """Fetch service settings for *name*."""
        return self._client.get_service_settings(name, **options)

    def update_protocols(
        self,
        name: str,
        protocols: builtins.list[str],
        **options: Unpack[AdminWriteOptions],
    ) -> ServiceSettingsResponse:
        """Update enabled protocols for *name*."""
        return self._client.update_protocols(name, protocols, **options)

    def update_access_policy(
        self,
        name: str,
        **options: Unpack[AccessPolicyUpdateOptions],
    ) -> ServiceSettingsResponse:
        """Update the access policy for *name*."""
        return self._client.update_access_policy(name, **options)

    def update_mapserver_settings(
        self,
        name: str,
        **options: Unpack[MapServerSettingsUpdateOptions],
    ) -> ServiceSettingsResponse:
        """Update MapServer render settings for *name*."""
        return self._client.update_mapserver_settings(name, **options)

    def move(
        self,
        service_name: str,
        folder_id: str | None,
        **options: Unpack[FolderMoveOptions],
    ) -> str | None:
        """Move *service_name* into *folder_id* (or root when ``None``)."""
        return self._client.move_service(service_name, folder_id, **options)


class AdminLayersClient:
    """Async resource sub-client for Honua Admin layer publishing and management."""

    def __init__(self, client: HonuaAdminClient) -> None:
        self._client = client

    def list(
        self,
        conn_id: str,
        **options: Unpack[LayerListOptions],
    ) -> list[PublishedLayerSummary]:
        """List published layers for *conn_id*."""
        return self._client.list_layers(conn_id, **options)

    def list_page(
        self,
        conn_id: str,
        query: LayerListQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> PublishedLayerPage:
        """List a single catalog page of published layers."""
        return self._client.list_layers_page(conn_id, query, **options)

    def publish(
        self,
        conn_id: str,
        request: PublishLayerRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> PublishedLayerSummary:
        """Publish a table as a layer on *conn_id*."""
        return self._client.publish_layer(conn_id, request, **options)

    def enable(
        self,
        conn_id: str,
        layer_id: int,
        **options: Unpack[LayerToggleOptions],
    ) -> PublishedLayerSummary:
        """Enable *layer_id* on *conn_id*."""
        return self._client.set_layer_enabled(conn_id, layer_id, enabled=True, **options)

    def disable(
        self,
        conn_id: str,
        layer_id: int,
        **options: Unpack[LayerToggleOptions],
    ) -> PublishedLayerSummary:
        """Disable *layer_id* on *conn_id*."""
        return self._client.set_layer_enabled(conn_id, layer_id, enabled=False, **options)

    def enable_service(
        self,
        conn_id: str,
        **options: Unpack[LayerToggleOptions],
    ) -> builtins.list[PublishedLayerSummary]:
        """Enable all layers in a service on *conn_id*."""
        return self._client.set_service_layers_enabled(conn_id, enabled=True, **options)

    def disable_service(
        self,
        conn_id: str,
        **options: Unpack[LayerToggleOptions],
    ) -> builtins.list[PublishedLayerSummary]:
        """Disable all layers in a service on *conn_id*."""
        return self._client.set_service_layers_enabled(conn_id, enabled=False, **options)

    def discover_tables(
        self,
        conn_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> TableDiscoveryResponse:
        """Discover publishable database tables on *conn_id*."""
        return self._client.discover_tables(conn_id, **options)

    def get_style(
        self,
        layer_id: int,
        **options: Unpack[AdminCallOptions],
    ) -> LayerStyleResponse:
        """Fetch the style definition attached to *layer_id*."""
        return self._client.get_layer_style(layer_id, **options)

    def update_style(
        self,
        layer_id: int,
        request: LayerStyleUpdateRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> LayerStyleResponse:
        """Update the style definition attached to *layer_id*."""
        return self._client.update_layer_style(layer_id, request, **options)

    def export(
        self,
        request: LayerExportRequest,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> LayerExportResult:
        """Export a published layer via the admin transfer workflow."""
        return self._client.export_layer(request, poll=poll, request_options=request_options)


class AdminFoldersClient:
    """Async resource sub-client for Honua Admin catalog folders."""

    def __init__(self, client: HonuaAdminClient) -> None:
        self._client = client

    def list(
        self,
        **options: Unpack[FolderCallOptions],
    ) -> tuple[list[Folder], str | None]:
        """List catalog folders and return ``(folders, etag)``."""
        return self._client.list_folders(**options)

    def create(
        self,
        name: str,
        *,
        if_match: str,
        **options: Unpack[FolderCreateOptions],
    ) -> tuple[Folder, str | None]:
        """Create a catalog folder."""
        return self._client.create_folder(name, if_match=if_match, **options)

    def update(
        self,
        folder_id: str,
        *,
        if_match: str,
        **options: Unpack[FolderUpdateOptions],
    ) -> tuple[Folder, str | None]:
        """Update an existing catalog folder."""
        return self._client.update_folder(folder_id, if_match=if_match, **options)

    def delete(
        self,
        folder_id: str,
        *,
        if_match: str,
        **options: Unpack[FolderCallOptions],
    ) -> str | None:
        """Delete a catalog folder."""
        return self._client.delete_folder(folder_id, if_match=if_match, **options)

    def move_service(
        self,
        service_name: str,
        folder_id: str | None,
        **options: Unpack[FolderMoveOptions],
    ) -> str | None:
        """Move *service_name* into *folder_id* (or root when ``None``)."""
        return self._client.move_service(service_name, folder_id, **options)
