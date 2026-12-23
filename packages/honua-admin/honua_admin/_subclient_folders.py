"""Domain sub-clients (sync & async) for Honua Admin catalog folders."""

from __future__ import annotations

from typing import Unpack

from honua_sdk.http import decode_model_list, encode_path_segment

from ._models import Folder
from ._subclient_options import (
    FolderCallOptions,
    FolderCreateOptions,
    FolderMoveOptions,
    FolderUpdateOptions,
)
from ._transport import (
    CatalogRequest,
    RawEndpoint,
    SupportsAsyncAdminTransport,
    SupportsSyncAdminTransport,
    build_catalog_endpoint,
    dispatch_raw_async,
    dispatch_raw_sync,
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


def _list_spec(options: FolderCallOptions) -> RawEndpoint[tuple[list[Folder], str | None]]:
    return build_catalog_endpoint(
        CatalogRequest("GET", "/api/v1/admin/folders"),
        options,
        lambda payload, etag: (decode_model_list(Folder.from_dict, payload), etag),
    )


def _create_spec(
    name: str, if_match: str, options: FolderCreateOptions
) -> RawEndpoint[tuple[Folder, str | None]]:
    return build_catalog_endpoint(
        CatalogRequest(
            "POST", "/api/v1/admin/folders", if_match=if_match, json_body=_create_folder_body(name, options)
        ),
        options,
        lambda payload, etag: (Folder.from_dict(payload), etag),
    )


def _update_spec(
    folder_id: str, if_match: str, options: FolderUpdateOptions
) -> RawEndpoint[tuple[Folder, str | None]]:
    return build_catalog_endpoint(
        CatalogRequest("PATCH", _folder_path(folder_id), if_match=if_match, json_body=_update_folder_body(options)),
        options,
        lambda payload, etag: (Folder.from_dict(payload), etag),
    )


def _delete_spec(folder_id: str, if_match: str, options: FolderCallOptions) -> RawEndpoint[str | None]:
    return build_catalog_endpoint(
        CatalogRequest("DELETE", _folder_path(folder_id), if_match=if_match),
        options,
        lambda _payload, etag: etag,
    )


def _move_service_spec(
    service_name: str, folder_id: str | None, options: FolderMoveOptions
) -> RawEndpoint[str | None]:
    return build_catalog_endpoint(
        CatalogRequest(
            "PUT",
            f"/api/v1/admin/services/{encode_path_segment(service_name)}/folder",
            if_match=options["if_match"],
            json_body={"folderId": folder_id},
        ),
        options,
        lambda _payload, etag: etag,
    )


class AdminFoldersClient:
    """Resource sub-client for Honua Admin catalog folders."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(self, **options: Unpack[FolderCallOptions]) -> tuple[list[Folder], str | None]:
        """List catalog folders and return ``(folders, etag)``."""
        return dispatch_raw_sync(self._client, _list_spec(options))

    def create(
        self, name: str, *, if_match: str, **options: Unpack[FolderCreateOptions]
    ) -> tuple[Folder, str | None]:
        """Create a catalog folder."""
        return dispatch_raw_sync(self._client, _create_spec(name, if_match, options))

    def update(
        self, folder_id: str, *, if_match: str, **options: Unpack[FolderUpdateOptions]
    ) -> tuple[Folder, str | None]:
        """Update an existing catalog folder."""
        return dispatch_raw_sync(self._client, _update_spec(folder_id, if_match, options))

    def delete(self, folder_id: str, *, if_match: str, **options: Unpack[FolderCallOptions]) -> str | None:
        """Delete a catalog folder."""
        return dispatch_raw_sync(self._client, _delete_spec(folder_id, if_match, options))

    def move_service(
        self, service_name: str, folder_id: str | None, **options: Unpack[FolderMoveOptions]
    ) -> str | None:
        """Move *service_name* into *folder_id* (or root when ``None``)."""
        return dispatch_raw_sync(self._client, _move_service_spec(service_name, folder_id, options))


class AsyncAdminFoldersClient:
    """Async resource sub-client for Honua Admin catalog folders."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(self, **options: Unpack[FolderCallOptions]) -> tuple[list[Folder], str | None]:
        """List catalog folders and return ``(folders, etag)``."""
        return await dispatch_raw_async(self._client, _list_spec(options))

    async def create(
        self, name: str, *, if_match: str, **options: Unpack[FolderCreateOptions]
    ) -> tuple[Folder, str | None]:
        """Create a catalog folder."""
        return await dispatch_raw_async(self._client, _create_spec(name, if_match, options))

    async def update(
        self, folder_id: str, *, if_match: str, **options: Unpack[FolderUpdateOptions]
    ) -> tuple[Folder, str | None]:
        """Update an existing catalog folder."""
        return await dispatch_raw_async(self._client, _update_spec(folder_id, if_match, options))

    async def delete(self, folder_id: str, *, if_match: str, **options: Unpack[FolderCallOptions]) -> str | None:
        """Delete a catalog folder."""
        return await dispatch_raw_async(self._client, _delete_spec(folder_id, if_match, options))

    async def move_service(
        self, service_name: str, folder_id: str | None, **options: Unpack[FolderMoveOptions]
    ) -> str | None:
        """Move *service_name* into *folder_id* (or root when ``None``)."""
        return await dispatch_raw_async(self._client, _move_service_spec(service_name, folder_id, options))
