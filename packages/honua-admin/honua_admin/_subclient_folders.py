"""Domain sub-clients (sync & async) for Honua Admin catalog folders."""

from __future__ import annotations

from typing import Unpack

from honua_sdk.http import encode_path_segment

from ._models import Folder
from ._subclient_options import (
    FolderCallOptions,
    FolderCreateOptions,
    FolderMoveOptions,
    FolderUpdateOptions,
)
from ._transport import (
    CatalogRequest,
    SupportsAsyncAdminTransport,
    SupportsSyncAdminTransport,
    catalog_request_async,
    catalog_request_sync,
)


def _create_folder_body(name: str, options: FolderCreateOptions) -> dict[str, str]:
    body = {"name": name}
    title = options.get("title")
    if title is not None:
        body["title"] = title
    return body


def _update_folder_body(options: FolderUpdateOptions) -> dict[str, str | None]:
    body: dict[str, str | None] = {}
    name = options.get("name")
    if name is not None:
        body["name"] = name
    if "title" in options and options["title"] is not Ellipsis:
        body["title"] = options["title"]
    return body


def _folder_path(folder_id: str) -> str:
    return f"/api/v1/admin/folders/{encode_path_segment(folder_id)}"


def _move_service_path(service_name: str) -> str:
    return f"/api/v1/admin/services/{encode_path_segment(service_name)}/folder"


class AdminFoldersClient:
    """Resource sub-client for Honua Admin catalog folders."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(self, **options: Unpack[FolderCallOptions]) -> tuple[list[Folder], str | None]:
        """List catalog folders and return ``(folders, etag)``."""
        req = CatalogRequest("GET", "/api/v1/admin/folders")
        payload, etag = catalog_request_sync(self._client, req, options)
        return [Folder.from_dict(folder) for folder in payload], etag

    def create(
        self,
        name: str,
        *,
        if_match: str,
        **options: Unpack[FolderCreateOptions],
    ) -> tuple[Folder, str | None]:
        """Create a catalog folder."""
        req = CatalogRequest(
            "POST", "/api/v1/admin/folders", if_match=if_match, json_body=_create_folder_body(name, options)
        )
        payload, etag = catalog_request_sync(self._client, req, options)
        return Folder.from_dict(payload), etag

    def update(
        self,
        folder_id: str,
        *,
        if_match: str,
        **options: Unpack[FolderUpdateOptions],
    ) -> tuple[Folder, str | None]:
        """Update an existing catalog folder."""
        req = CatalogRequest(
            "PATCH", _folder_path(folder_id), if_match=if_match, json_body=_update_folder_body(options)
        )
        payload, etag = catalog_request_sync(self._client, req, options)
        return Folder.from_dict(payload), etag

    def delete(
        self,
        folder_id: str,
        *,
        if_match: str,
        **options: Unpack[FolderCallOptions],
    ) -> str | None:
        """Delete a catalog folder."""
        req = CatalogRequest("DELETE", _folder_path(folder_id), if_match=if_match)
        _, etag = catalog_request_sync(self._client, req, options)
        return etag

    def move_service(
        self,
        service_name: str,
        folder_id: str | None,
        **options: Unpack[FolderMoveOptions],
    ) -> str | None:
        """Move *service_name* into *folder_id* (or root when ``None``)."""
        req = CatalogRequest(
            "PUT",
            _move_service_path(service_name),
            if_match=options["if_match"],
            json_body={"folderId": folder_id},
        )
        _, etag = catalog_request_sync(self._client, req, options)
        return etag


class AsyncAdminFoldersClient:
    """Async resource sub-client for Honua Admin catalog folders."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(self, **options: Unpack[FolderCallOptions]) -> tuple[list[Folder], str | None]:
        """List catalog folders and return ``(folders, etag)``."""
        req = CatalogRequest("GET", "/api/v1/admin/folders")
        payload, etag = await catalog_request_async(self._client, req, options)
        return [Folder.from_dict(folder) for folder in payload], etag

    async def create(
        self,
        name: str,
        *,
        if_match: str,
        **options: Unpack[FolderCreateOptions],
    ) -> tuple[Folder, str | None]:
        """Create a catalog folder."""
        req = CatalogRequest(
            "POST", "/api/v1/admin/folders", if_match=if_match, json_body=_create_folder_body(name, options)
        )
        payload, etag = await catalog_request_async(self._client, req, options)
        return Folder.from_dict(payload), etag

    async def update(
        self,
        folder_id: str,
        *,
        if_match: str,
        **options: Unpack[FolderUpdateOptions],
    ) -> tuple[Folder, str | None]:
        """Update an existing catalog folder."""
        req = CatalogRequest(
            "PATCH", _folder_path(folder_id), if_match=if_match, json_body=_update_folder_body(options)
        )
        payload, etag = await catalog_request_async(self._client, req, options)
        return Folder.from_dict(payload), etag

    async def delete(
        self,
        folder_id: str,
        *,
        if_match: str,
        **options: Unpack[FolderCallOptions],
    ) -> str | None:
        """Delete a catalog folder."""
        req = CatalogRequest("DELETE", _folder_path(folder_id), if_match=if_match)
        _, etag = await catalog_request_async(self._client, req, options)
        return etag

    async def move_service(
        self,
        service_name: str,
        folder_id: str | None,
        **options: Unpack[FolderMoveOptions],
    ) -> str | None:
        """Move *service_name* into *folder_id* (or root when ``None``)."""
        req = CatalogRequest(
            "PUT",
            _move_service_path(service_name),
            if_match=options["if_match"],
            json_body={"folderId": folder_id},
        )
        _, etag = await catalog_request_async(self._client, req, options)
        return etag
