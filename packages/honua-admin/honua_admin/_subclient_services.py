"""Domain sub-clients (sync & async) for Honua Admin service management."""

from __future__ import annotations

import builtins
from itertools import count
from operator import attrgetter
from typing import Any, Unpack

from honua_sdk.http import PagePosition, PageReading, encode_path_segment, walk_pages, walk_pages_async

from . import _endpoints
from ._catalog import ServiceListPage, ServiceListQuery
from ._models import AdminServiceSummary, ServiceSettingsResponse, _to_camel
from ._subclient_folders import AdminFoldersClient, AsyncAdminFoldersClient
from ._subclient_options import (
    AccessPolicyUpdateOptions,
    AdminCallOptions,
    AdminWriteOptions,
    FolderMoveOptions,
    MapServerSettingsUpdateOptions,
)
from ._transport import (
    JsonEndpoint,
    SupportsAsyncAdminTransport,
    SupportsSyncAdminTransport,
    dispatch_json_async,
    dispatch_json_sync,
)


def _service_page_params(query: ServiceListQuery | None) -> dict[str, str]:
    selected = query or ServiceListQuery()
    return _endpoints.admin_catalog_params(
        page=selected.page,
        page_size=selected.page_size,
        name_query=selected.name_query,
        extra=(("folderId", selected.folder_id),),
    )


def _access_policy_body(options: AccessPolicyUpdateOptions) -> dict[str, Any]:
    return {
        key: value
        for key, value in {
            "allowAnonymous": options.get("allow_anonymous"),
            "allowAnonymousWrite": options.get("allow_anonymous_write"),
            "allowedRoles": options.get("allowed_roles"),
            "allowedWriteRoles": options.get("allowed_write_roles"),
        }.items()
        if value is not None
    }


def _mapserver_settings_body(options: MapServerSettingsUpdateOptions) -> dict[str, Any]:
    explicit: dict[str, Any] = {
        "max_image_width": options.get("max_image_width"),
        "max_image_height": options.get("max_image_height"),
        "default_image_width": options.get("default_image_width"),
        "default_image_height": options.get("default_image_height"),
        "default_dpi": options.get("default_dpi"),
        "default_format": options.get("default_format"),
        "default_transparent": options.get("default_transparent"),
        "max_features_per_layer": options.get("max_features_per_layer"),
    }
    merged: dict[str, Any] = {k: v for k, v in explicit.items() if v is not None}
    extra_settings = options.get("extra_settings")
    if extra_settings:
        for key, value in extra_settings.items():
            merged.setdefault(key, value)
    return {_to_camel(key): value for key, value in merged.items()}


def _list_page_spec(query: ServiceListQuery | None, options: AdminCallOptions) -> JsonEndpoint[ServiceListPage]:
    return JsonEndpoint(
        "GET",
        "/api/v1/admin/services/",
        ServiceListPage.from_dict,
        params=_service_page_params(query),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _get_settings_spec(name: str, options: AdminCallOptions) -> JsonEndpoint[ServiceSettingsResponse]:
    return JsonEndpoint(
        "GET",
        f"/api/v1/admin/services/{encode_path_segment(name)}/settings",
        ServiceSettingsResponse.from_dict,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _update_protocols_spec(
    name: str, protocols: builtins.list[str], options: AdminWriteOptions
) -> JsonEndpoint[ServiceSettingsResponse]:
    return JsonEndpoint(
        "PUT",
        f"/api/v1/admin/services/{encode_path_segment(name)}/protocols",
        ServiceSettingsResponse.from_dict,
        json_body=protocols,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _update_access_policy_spec(
    name: str, options: AccessPolicyUpdateOptions
) -> JsonEndpoint[ServiceSettingsResponse]:
    return JsonEndpoint(
        "PUT",
        _endpoints.SERVICE_ACCESS_POLICY_PATH.format(name=encode_path_segment(name)),
        ServiceSettingsResponse.from_dict,
        json_body=_access_policy_body(options),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _update_mapserver_spec(
    name: str, options: MapServerSettingsUpdateOptions
) -> JsonEndpoint[ServiceSettingsResponse]:
    return JsonEndpoint(
        "PUT",
        f"/api/v1/admin/services/{encode_path_segment(name)}/mapserver",
        ServiceSettingsResponse.from_dict,
        json_body=_mapserver_settings_body(options),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


class AdminServicesClient:
    """Resource sub-client for Honua Admin service management."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(self, **options: Unpack[AdminCallOptions]) -> list[AdminServiceSummary]:
        """List all published services."""
        page_numbers = count(_endpoints.DEFAULT_CATALOG_PAGE)

        def fetch(_: PagePosition) -> PageReading[ServiceListPage]:
            page = self.list_page(ServiceListQuery(page=next(page_numbers)), **options)
            return _endpoints.catalog_page_reading(page, attrgetter("service_name"))

        return [item for page in walk_pages(fetch, _endpoints.CATALOG_WINDOW) for item in page.items]

    def list_page(
        self, query: ServiceListQuery | None = None, **options: Unpack[AdminCallOptions]
    ) -> ServiceListPage:
        """List a single catalog page of services."""
        return dispatch_json_sync(self._client, _list_page_spec(query, options))

    def get_settings(self, name: str, **options: Unpack[AdminCallOptions]) -> ServiceSettingsResponse:
        """Fetch service settings for *name*."""
        return dispatch_json_sync(self._client, _get_settings_spec(name, options))

    def update_protocols(
        self, name: str, protocols: builtins.list[str], **options: Unpack[AdminWriteOptions]
    ) -> ServiceSettingsResponse:
        """Update enabled protocols for *name*."""
        return dispatch_json_sync(self._client, _update_protocols_spec(name, protocols, options))

    def update_access_policy(
        self, name: str, **options: Unpack[AccessPolicyUpdateOptions]
    ) -> ServiceSettingsResponse:
        """Apply new access-policy settings to service *name*."""
        return dispatch_json_sync(self._client, _update_access_policy_spec(name, options))

    def update_mapserver_settings(
        self, name: str, **options: Unpack[MapServerSettingsUpdateOptions]
    ) -> ServiceSettingsResponse:
        """Update MapServer render settings for *name*."""
        return dispatch_json_sync(self._client, _update_mapserver_spec(name, options))

    def move(
        self, service_name: str, folder_id: str | None, **options: Unpack[FolderMoveOptions]
    ) -> str | None:
        """Move *service_name* into *folder_id* (or root when ``None``)."""
        return AdminFoldersClient(self._client).move_service(service_name, folder_id, **options)


class AsyncAdminServicesClient:
    """Async resource sub-client for Honua Admin service management."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(self, **options: Unpack[AdminCallOptions]) -> list[AdminServiceSummary]:
        """List all published services."""
        page_numbers = count(_endpoints.DEFAULT_CATALOG_PAGE)

        async def fetch(_: PagePosition) -> PageReading[ServiceListPage]:
            page = await self.list_page(ServiceListQuery(page=next(page_numbers)), **options)
            return _endpoints.catalog_page_reading(page, attrgetter("service_name"))

        return [item async for page in walk_pages_async(fetch, _endpoints.CATALOG_WINDOW) for item in page.items]

    async def list_page(
        self, query: ServiceListQuery | None = None, **options: Unpack[AdminCallOptions]
    ) -> ServiceListPage:
        """List a single catalog page of services."""
        return await dispatch_json_async(self._client, _list_page_spec(query, options))

    async def get_settings(self, name: str, **options: Unpack[AdminCallOptions]) -> ServiceSettingsResponse:
        """Fetch service settings for *name*."""
        return await dispatch_json_async(self._client, _get_settings_spec(name, options))

    async def update_protocols(
        self, name: str, protocols: builtins.list[str], **options: Unpack[AdminWriteOptions]
    ) -> ServiceSettingsResponse:
        """Update enabled protocols for *name*."""
        return await dispatch_json_async(self._client, _update_protocols_spec(name, protocols, options))

    async def update_access_policy(
        self, name: str, **options: Unpack[AccessPolicyUpdateOptions]
    ) -> ServiceSettingsResponse:
        """Apply new access-policy settings to service *name*."""
        return await dispatch_json_async(self._client, _update_access_policy_spec(name, options))

    async def update_mapserver_settings(
        self, name: str, **options: Unpack[MapServerSettingsUpdateOptions]
    ) -> ServiceSettingsResponse:
        """Update MapServer render settings for *name*."""
        return await dispatch_json_async(self._client, _update_mapserver_spec(name, options))

    async def move(
        self, service_name: str, folder_id: str | None, **options: Unpack[FolderMoveOptions]
    ) -> str | None:
        """Move *service_name* into *folder_id* (or root when ``None``)."""
        return await AsyncAdminFoldersClient(self._client).move_service(service_name, folder_id, **options)
