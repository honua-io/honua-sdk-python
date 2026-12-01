"""Unit tests for Honua Admin resource sub-clients (sync and async)."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from honua_admin import (
    AdminConnectionsClient,
    AdminFoldersClient,
    AdminLayersClient,
    AdminProposalsClient,
    AdminServicesClient,
    AdminStylesClient,
    AsyncAdminConnectionsClient,
    AsyncAdminFoldersClient,
    AsyncAdminLayersClient,
    AsyncAdminProposalsClient,
    AsyncAdminServicesClient,
    AsyncAdminStylesClient,
    AsyncHonuaAdminClient,
    CreateSecureConnectionRequest,
    HonuaAdminClient,
    LayerExportRequest,
    LayerStyleUpdateRequest,
    PublishLayerRequest,
    UpdateSecureConnectionRequest,
)


def _make_sync_admin() -> HonuaAdminClient:
    return HonuaAdminClient("https://admin.example.com", api_key="test-key")


def _make_async_admin() -> AsyncHonuaAdminClient:
    return AsyncHonuaAdminClient("https://admin.example.com", api_key="test-key")


def test_sync_subclient_properties_return_typed_wrappers() -> None:
    admin = _make_sync_admin()
    try:
        assert isinstance(admin.services, AdminServicesClient)
        assert isinstance(admin.layers, AdminLayersClient)
        assert isinstance(admin.connections, AdminConnectionsClient)
        assert isinstance(admin.folders, AdminFoldersClient)
        assert isinstance(admin.styles, AdminStylesClient)
        assert isinstance(admin.proposals, AdminProposalsClient)
    finally:
        admin.close()


def test_async_subclient_properties_return_typed_wrappers() -> None:
    async def _run() -> None:
        admin = _make_async_admin()
        try:
            assert isinstance(admin.services, AsyncAdminServicesClient)
            assert isinstance(admin.layers, AsyncAdminLayersClient)
            assert isinstance(admin.connections, AsyncAdminConnectionsClient)
            assert isinstance(admin.folders, AsyncAdminFoldersClient)
            assert isinstance(admin.styles, AsyncAdminStylesClient)
            assert isinstance(admin.proposals, AsyncAdminProposalsClient)
        finally:
            await admin.close()

    asyncio.run(_run())


def test_sync_services_subclient_delegates(monkeypatch: pytest.MonkeyPatch) -> None:
    admin = _make_sync_admin()
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def _stub(name: str) -> MagicMock:
        return MagicMock(side_effect=lambda *a, **kw: calls.append((name, a, kw)) or name)

    for method in (
        "list_services",
        "list_services_page",
        "get_service_settings",
        "update_protocols",
        "update_access_policy",
        "update_mapserver_settings",
        "move_service",
    ):
        monkeypatch.setattr(admin, method, _stub(method))

    try:
        assert admin.services.list(timeout=5.0) == "list_services"
        assert admin.services.list_page(None, timeout=5.0) == "list_services_page"
        assert admin.services.get_settings("parcels") == "get_service_settings"
        assert admin.services.update_protocols("parcels", ["FeatureServer"]) == "update_protocols"
        assert admin.services.update_access_policy("parcels", allow_anonymous=True) == "update_access_policy"
        assert admin.services.update_mapserver_settings("parcels", max_image_width=2048) == "update_mapserver_settings"
        assert admin.services.move("parcels", "folder-1", if_match='"v1"') == "move_service"
    finally:
        admin.close()

    assert [name for name, _, _ in calls] == [
        "list_services",
        "list_services_page",
        "get_service_settings",
        "update_protocols",
        "update_access_policy",
        "update_mapserver_settings",
        "move_service",
    ]
    assert calls[4][2] == {"allow_anonymous": True}
    assert calls[6][1:] == (("parcels", "folder-1"), {"if_match": '"v1"'})


def test_sync_layers_subclient_delegates(monkeypatch: pytest.MonkeyPatch) -> None:
    admin = _make_sync_admin()
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def _stub(name: str) -> MagicMock:
        return MagicMock(side_effect=lambda *a, **kw: calls.append((name, a, kw)) or name)

    for method in (
        "list_layers",
        "list_layers_page",
        "publish_layer",
        "set_layer_enabled",
        "set_service_layers_enabled",
        "discover_tables",
        "get_layer_style",
        "update_layer_style",
        "export_layer",
    ):
        monkeypatch.setattr(admin, method, _stub(method))

    pub_req = PublishLayerRequest(schema="public", table="parcels", layer_name="Parcels")
    style_req = LayerStyleUpdateRequest(drawing_info={"renderer": {}})
    export_req = LayerExportRequest(service_name="parcels", layer_index=0, format="geojson")
    try:
        assert admin.layers.list("c1", service_name="parcels") == "list_layers"
        assert admin.layers.list_page("c1") == "list_layers_page"
        assert admin.layers.publish("c1", pub_req) == "publish_layer"
        assert admin.layers.enable("c1", 3, service_name="parcels") == "set_layer_enabled"
        assert admin.layers.disable("c1", 3) == "set_layer_enabled"
        assert admin.layers.enable_service("c1", service_name="parcels") == "set_service_layers_enabled"
        assert admin.layers.disable_service("c1") == "set_service_layers_enabled"
        assert admin.layers.discover_tables("c1") == "discover_tables"
        assert admin.layers.get_style(3) == "get_layer_style"
        assert admin.layers.update_style(3, style_req) == "update_layer_style"
        assert admin.layers.export(export_req) == "export_layer"
    finally:
        admin.close()

    assert calls[3][1:] == (("c1", 3), {"enabled": True, "service_name": "parcels"})
    assert calls[4][1:] == (("c1", 3), {"enabled": False})
    assert calls[5][1:] == (("c1",), {"enabled": True, "service_name": "parcels"})
    assert calls[6][1:] == (("c1",), {"enabled": False})


def test_sync_connections_and_folders_subclients_delegate(monkeypatch: pytest.MonkeyPatch) -> None:
    admin = _make_sync_admin()
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def _stub(name: str) -> MagicMock:
        return MagicMock(side_effect=lambda *a, **kw: calls.append((name, a, kw)) or name)

    for method in (
        "list_connections",
        "get_connection",
        "create_connection",
        "test_draft_connection",
        "update_connection",
        "test_connection",
        "delete_connection",
        "validate_encryption",
        "rotate_encryption_key",
        "list_folders",
        "create_folder",
        "update_folder",
        "delete_folder",
        "move_service",
    ):
        monkeypatch.setattr(admin, method, _stub(method))

    create_req = CreateSecureConnectionRequest(
        name="pg", host="db.internal", port=5432, database_name="gis", username="u", password="p"
    )
    update_req = UpdateSecureConnectionRequest(host="db2.internal")
    try:
        admin.connections.list()
        admin.connections.get("c1")
        admin.connections.create(create_req)
        admin.connections.test_draft(create_req)
        admin.connections.update("c1", update_req)
        admin.connections.test("c1")
        admin.connections.delete("c1")
        admin.connections.validate_encryption()
        admin.connections.rotate_encryption_key()
        admin.folders.list(namespace="default")
        admin.folders.create("ops", if_match='"v1"', title="Ops")
        admin.folders.update("f1", if_match='"v1"', name="ops2")
        admin.folders.delete("f1", if_match='"v2"')
        admin.folders.move_service("parcels", "f1", if_match='"v2"')
    finally:
        admin.close()

    assert len(calls) == 14
    assert calls[10] == ("create_folder", ("ops",), {"if_match": '"v1"', "title": "Ops"})
    assert calls[13] == ("move_service", ("parcels", "f1"), {"if_match": '"v2"'})


def test_sync_styles_and_proposals_subclients_delegate(monkeypatch: pytest.MonkeyPatch) -> None:
    admin = _make_sync_admin()
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def _stub(name: str) -> MagicMock:
        return MagicMock(side_effect=lambda *a, **kw: calls.append((name, a, kw)) or name)

    for method in (
        "list_styles",
        "get_stylesheet",
        "get_style_metadata",
        "update_style",
        "get_layer_style",
        "update_layer_style",
        "list_proposals",
        "get_proposal",
        "approve_proposal",
        "reject_proposal",
    ):
        monkeypatch.setattr(admin, method, _stub(method))

    style_req = LayerStyleUpdateRequest(drawing_info={"renderer": {}})
    try:
        admin.styles.list()
        admin.styles.get_stylesheet("roads")
        admin.styles.get_metadata("roads")
        admin.styles.update("roads", {"version": 8}, strict=True)
        admin.styles.get_layer_style(1)
        admin.styles.update_layer_style(1, style_req)
        admin.proposals.list(status="pending")
        admin.proposals.get("p1")
        admin.proposals.approve("p1")
        admin.proposals.reject("p1", "not ready")
    finally:
        admin.close()

    assert [name for name, _, _ in calls] == [
        "list_styles",
        "get_stylesheet",
        "get_style_metadata",
        "update_style",
        "get_layer_style",
        "update_layer_style",
        "list_proposals",
        "get_proposal",
        "approve_proposal",
        "reject_proposal",
    ]
    assert calls[3][2] == {"strict": True}
    assert calls[9][1] == ("p1", "not ready")


def test_async_subclients_delegate_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _run() -> None:
        admin = _make_async_admin()
        calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

        def _stub(name: str) -> AsyncMock:
            async def _impl(*args: Any, **kwargs: Any) -> str:
                calls.append((name, args, kwargs))
                return name

            return AsyncMock(side_effect=_impl)

        for method in (
            "list_services",
            "set_layer_enabled",
            "set_service_layers_enabled",
            "get_connection",
            "list_folders",
            "get_style_metadata",
            "approve_proposal",
            "reject_proposal",
        ):
            monkeypatch.setattr(admin, method, _stub(method))

        try:
            assert await admin.services.list() == "list_services"
            assert await admin.layers.enable("c1", 2) == "set_layer_enabled"
            assert await admin.layers.disable_service("c1") == "set_service_layers_enabled"
            assert await admin.connections.get("c1") == "get_connection"
            assert await admin.folders.list() == "list_folders"
            assert await admin.styles.get_metadata("roads") == "get_style_metadata"
            assert await admin.proposals.approve("p1") == "approve_proposal"
            assert await admin.proposals.reject("p1", "no") == "reject_proposal"
        finally:
            await admin.close()

        assert [name for name, _, _ in calls] == [
            "list_services",
            "set_layer_enabled",
            "set_service_layers_enabled",
            "get_connection",
            "list_folders",
            "get_style_metadata",
            "approve_proposal",
            "reject_proposal",
        ]

    asyncio.run(_run())
