"""Domain sub-clients (sync & async) for Honua Admin service management."""

from __future__ import annotations

import builtins
from typing import Any, Unpack

from honua_sdk.http import encode_path_segment

from . import _endpoints
from ._catalog import ServiceListPage, ServiceListQuery
from ._models import ServiceSettingsResponse, ServiceSummary, _to_camel
from ._subclient_folders import AdminFoldersClient, AsyncAdminFoldersClient
from ._subclient_options import (
    AccessPolicyUpdateOptions,
    AdminCallOptions,
    AdminWriteOptions,
    FolderMoveOptions,
    MapServerSettingsUpdateOptions,
)
from ._transport import SupportsAsyncAdminTransport, SupportsSyncAdminTransport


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


class AdminServicesClient:
    """Resource sub-client for Honua Admin service management."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(self, **options: Unpack[AdminCallOptions]) -> list[ServiceSummary]:
        """List all published services."""
        collected: list[ServiceSummary] = []
        page_number = _endpoints.DEFAULT_CATALOG_PAGE
        while True:
            page = self.list_page(ServiceListQuery(page=page_number), **options)
            advanced = _endpoints._advance_catalog_page(collected, page)
            if advanced is None:
                return collected
            page_number = advanced

    def list_page(
        self,
        query: ServiceListQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> ServiceListPage:
        """List a single catalog page of services."""
        data = self._client._request_json(
            "GET",
            "/api/v1/admin/services/",
            params=_service_page_params(query),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return ServiceListPage.from_dict(data)

    def get_settings(
        self,
        name: str,
        **options: Unpack[AdminCallOptions],
    ) -> ServiceSettingsResponse:
        """Fetch service settings for *name*."""
        data = self._client._request_json(
            "GET",
            f"/api/v1/admin/services/{encode_path_segment(name)}/settings",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return ServiceSettingsResponse.from_dict(data)

    def update_protocols(
        self,
        name: str,
        protocols: builtins.list[str],
        **options: Unpack[AdminWriteOptions],
    ) -> ServiceSettingsResponse:
        """Update enabled protocols for *name*."""
        data = self._client._request_json(
            "PUT",
            f"/api/v1/admin/services/{encode_path_segment(name)}/protocols",
            json_body=protocols,
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return ServiceSettingsResponse.from_dict(data)

    def update_access_policy(
        self,
        name: str,
        **options: Unpack[AccessPolicyUpdateOptions],
    ) -> ServiceSettingsResponse:
        """Update the access policy for *name*."""
        data = self._client._request_json(
            "PUT",
            _endpoints.SERVICE_ACCESS_POLICY_PATH.format(name=encode_path_segment(name)),
            json_body=_access_policy_body(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return ServiceSettingsResponse.from_dict(data)

    def update_mapserver_settings(
        self,
        name: str,
        **options: Unpack[MapServerSettingsUpdateOptions],
    ) -> ServiceSettingsResponse:
        """Update MapServer render settings for *name*."""
        data = self._client._request_json(
            "PUT",
            f"/api/v1/admin/services/{encode_path_segment(name)}/mapserver",
            json_body=_mapserver_settings_body(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return ServiceSettingsResponse.from_dict(data)

    def move(
        self,
        service_name: str,
        folder_id: str | None,
        **options: Unpack[FolderMoveOptions],
    ) -> str | None:
        """Move *service_name* into *folder_id* (or root when ``None``)."""
        return AdminFoldersClient(self._client).move_service(service_name, folder_id, **options)


class AsyncAdminServicesClient:
    """Async resource sub-client for Honua Admin service management."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(self, **options: Unpack[AdminCallOptions]) -> list[ServiceSummary]:
        """List all published services."""
        collected: list[ServiceSummary] = []
        page_number = _endpoints.DEFAULT_CATALOG_PAGE
        while True:
            page = await self.list_page(ServiceListQuery(page=page_number), **options)
            advanced = _endpoints._advance_catalog_page(collected, page)
            if advanced is None:
                return collected
            page_number = advanced

    async def list_page(
        self,
        query: ServiceListQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> ServiceListPage:
        """List a single catalog page of services."""
        data = await self._client._request_json(
            "GET",
            "/api/v1/admin/services/",
            params=_service_page_params(query),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return ServiceListPage.from_dict(data)

    async def get_settings(
        self,
        name: str,
        **options: Unpack[AdminCallOptions],
    ) -> ServiceSettingsResponse:
        """Fetch service settings for *name*."""
        data = await self._client._request_json(
            "GET",
            f"/api/v1/admin/services/{encode_path_segment(name)}/settings",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return ServiceSettingsResponse.from_dict(data)

    async def update_protocols(
        self,
        name: str,
        protocols: builtins.list[str],
        **options: Unpack[AdminWriteOptions],
    ) -> ServiceSettingsResponse:
        """Update enabled protocols for *name*."""
        data = await self._client._request_json(
            "PUT",
            f"/api/v1/admin/services/{encode_path_segment(name)}/protocols",
            json_body=protocols,
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return ServiceSettingsResponse.from_dict(data)

    async def update_access_policy(
        self,
        name: str,
        **options: Unpack[AccessPolicyUpdateOptions],
    ) -> ServiceSettingsResponse:
        """Update the access policy for *name*."""
        data = await self._client._request_json(
            "PUT",
            _endpoints.SERVICE_ACCESS_POLICY_PATH.format(name=encode_path_segment(name)),
            json_body=_access_policy_body(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return ServiceSettingsResponse.from_dict(data)

    async def update_mapserver_settings(
        self,
        name: str,
        **options: Unpack[MapServerSettingsUpdateOptions],
    ) -> ServiceSettingsResponse:
        """Update MapServer render settings for *name*."""
        data = await self._client._request_json(
            "PUT",
            f"/api/v1/admin/services/{encode_path_segment(name)}/mapserver",
            json_body=_mapserver_settings_body(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return ServiceSettingsResponse.from_dict(data)

    async def move(
        self,
        service_name: str,
        folder_id: str | None,
        **options: Unpack[FolderMoveOptions],
    ) -> str | None:
        """Move *service_name* into *folder_id* (or root when ``None``)."""
        return await AsyncAdminFoldersClient(self._client).move_service(service_name, folder_id, **options)
