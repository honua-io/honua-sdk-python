"""Unit tests for Honua Admin domain sub-clients (sync and async)."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Mapping
from typing import Any

import httpx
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
    LayerExportResult,
    LayerStyleUpdateRequest,
    PublishLayerRequest,
    UpdateSecureConnectionRequest,
)


class _RecordingSyncTransport:
    """Minimal transport satisfying ``SupportsSyncAdminLayerTransport`` without HonuaAdminClient."""

    def __init__(self, json_responder: Any, raw_responder: Any | None = None) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self._json_responder = json_responder
        self._raw_responder = raw_responder

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        self.calls.append((method, path, kwargs))
        if self._raw_responder is not None:
            return self._raw_responder(method, path, kwargs)
        return httpx.Response(200, json={"success": True, "data": self._json_responder(method, path, kwargs)})

    def _request_json(self, method: str, path: str, **kwargs: Any) -> Any:
        self.calls.append((method, path, kwargs))
        return self._json_responder(method, path, kwargs)

    def _idempotency_headers(
        self, idempotency_key: str | None, extra: Mapping[str, str] | None = None
    ) -> dict[str, str] | None:
        headers = dict(extra or {})
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        return headers or None

    def export_layer(self, request: LayerExportRequest, **kwargs: Any) -> LayerExportResult:
        self.calls.append(("EXPORT", request.service_name, kwargs))
        return LayerExportResult(status="completed", content_type="application/geo+json", bytes_written=2, content=b"{}")


class _RecordingAsyncTransport:
    """Minimal transport satisfying ``SupportsAsyncAdminLayerTransport`` without AsyncHonuaAdminClient."""

    def __init__(self, json_responder: Any, raw_responder: Any | None = None) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self._json_responder = json_responder
        self._raw_responder = raw_responder

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        self.calls.append((method, path, kwargs))
        if self._raw_responder is not None:
            return self._raw_responder(method, path, kwargs)
        return httpx.Response(200, json={"success": True, "data": self._json_responder(method, path, kwargs)})

    async def _request_json(self, method: str, path: str, **kwargs: Any) -> Any:
        self.calls.append((method, path, kwargs))
        return self._json_responder(method, path, kwargs)

    def _idempotency_headers(
        self, idempotency_key: str | None, extra: Mapping[str, str] | None = None
    ) -> dict[str, str] | None:
        headers = dict(extra or {})
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        return headers or None

    async def export_layer(self, request: LayerExportRequest, **kwargs: Any) -> LayerExportResult:
        self.calls.append(("EXPORT", request.service_name, kwargs))
        return LayerExportResult(status="completed", content_type="application/geo+json", bytes_written=2, content=b"{}")


def test_sync_subclient_properties_return_typed_wrappers() -> None:
    with HonuaAdminClient("https://admin.example.com", api_key="test-key") as admin:
        assert isinstance(admin.services, AdminServicesClient)
        assert isinstance(admin.layers, AdminLayersClient)
        assert isinstance(admin.connections, AdminConnectionsClient)
        assert isinstance(admin.folders, AdminFoldersClient)
        assert isinstance(admin.styles, AdminStylesClient)
        assert isinstance(admin.proposals, AdminProposalsClient)


def test_async_subclient_properties_return_typed_wrappers() -> None:
    async def _run() -> None:
        async with AsyncHonuaAdminClient("https://admin.example.com", api_key="test-key") as admin:
            assert isinstance(admin.services, AsyncAdminServicesClient)
            assert isinstance(admin.layers, AsyncAdminLayersClient)
            assert isinstance(admin.connections, AsyncAdminConnectionsClient)
            assert isinstance(admin.folders, AsyncAdminFoldersClient)
            assert isinstance(admin.styles, AsyncAdminStylesClient)
            assert isinstance(admin.proposals, AsyncAdminProposalsClient)

    asyncio.run(_run())


_SERVICE_SUMMARY = {
    "serviceName": "parcels",
    "description": "Parcels service",
    "layerCount": 1,
    "enabledProtocols": ["FeatureServer"],
}
_SERVICE_SETTINGS = {
    "serviceName": "parcels",
    "description": "Parcels service",
    "enabledProtocols": ["FeatureServer"],
    "availableProtocols": ["FeatureServer"],
    "accessPolicy": None,
    "timeInfo": None,
    "mapServer": None,
}
_LAYER_SUMMARY = {
    "storageLayerId": 3,
    "layerName": "Parcels",
    "schema": "public",
    "table": "parcels",
    "description": None,
    "geometryType": "Polygon",
    "srid": 4326,
    "primaryKey": "id",
    "fieldCount": 4,
    "enabled": True,
    "serviceName": "parcels",
}
_CONN_SUMMARY = {
    "connectionId": "c1",
    "name": "pg",
    "description": None,
    "host": "db.internal",
    "port": 5432,
    "databaseName": "gis",
    "username": "u",
    "sslRequired": True,
    "sslMode": "require",
    "storageType": "PostgreSQL",
    "isActive": True,
    "healthStatus": "Healthy",
    "lastHealthCheck": None,
    "createdAt": None,
    "createdBy": None,
}
_CONN_DETAIL = {
    **_CONN_SUMMARY,
    "credentialReference": None,
    "encryptionVersion": 1,
    "updatedAt": None,
}
_FOLDER = {
    "metadata": {"id": "f1", "name": "ops", "title": "Ops", "tenant": None},
    "previousNames": [],
    "deleted": False,
}
_PROPOSAL = {
    "proposalId": "p1",
    "kind": "PublishLayer",
    "status": "AwaitingApproval",
    "summary": "Publish parcels",
    "riskLevel": "Low",
}


def test_sync_services_subclient_runs_against_narrow_transport() -> None:
    def _respond(method: str, path: str, _kwargs: dict[str, Any]) -> Any:
        if path == "/api/v1/admin/services/":
            return {"items": [_SERVICE_SUMMARY], "page": 1, "pageSize": 100, "total": 1}
        if path.endswith("/folder"):
            return None
        return _SERVICE_SETTINGS

    def _raw(method: str, path: str, _kwargs: dict[str, Any]) -> httpx.Response:
        return httpx.Response(200, headers={"ETag": '"v2"'}, json={"success": True, "data": None})

    transport = _RecordingSyncTransport(_respond, raw_responder=_raw)
    services = AdminServicesClient(transport)

    assert len(services.list(timeout=5.0)) == 1
    assert services.list_page().total == 1
    assert services.get_settings("parcels").service_name == "parcels"
    assert services.update_protocols("parcels", ["FeatureServer"]).service_name == "parcels"
    assert services.update_access_policy("parcels", allow_anonymous=True).service_name == "parcels"
    assert services.update_mapserver_settings("parcels", max_image_width=2048).service_name == "parcels"
    assert services.move("parcels", "folder-1", if_match='"v1"') == '"v2"'

    assert [(m, p) for m, p, _ in transport.calls] == [
        ("GET", "/api/v1/admin/services/"),
        ("GET", "/api/v1/admin/services/"),
        ("GET", "/api/v1/admin/services/parcels/settings"),
        ("PUT", "/api/v1/admin/services/parcels/protocols"),
        ("PUT", "/api/v1/admin/services/parcels/access-policy"),
        ("PUT", "/api/v1/admin/services/parcels/mapserver"),
        ("PUT", "/api/v1/admin/services/parcels/folder"),
    ]
    assert transport.calls[4][2]["json_body"] == {"allowAnonymous": True}
    assert transport.calls[5][2]["json_body"] == {"maxImageWidth": 2048}


def test_sync_layers_subclient_runs_against_narrow_transport() -> None:
    def _respond(method: str, path: str, _kwargs: dict[str, Any]) -> Any:
        if path.endswith("/layers") and method == "GET":
            return {"items": [_LAYER_SUMMARY], "page": 1, "pageSize": 100, "total": 1}
        if path.endswith("/layers/enabled"):
            return [_LAYER_SUMMARY]
        if path.endswith("/tables"):
            return {"connectionId": "c1", "connectionName": "pg", "tables": []}
        if path.endswith("/style"):
            return {"mapLibreStyle": None, "drawingInfo": {"renderer": {}}}
        return _LAYER_SUMMARY

    transport = _RecordingSyncTransport(_respond)
    layers = AdminLayersClient(transport)

    pub_req = PublishLayerRequest(schema="public", table="parcels", layer_name="Parcels")
    style_req = LayerStyleUpdateRequest(drawing_info={"renderer": {}})
    export_req = LayerExportRequest(service_name="parcels", layer_index=0, format="geojson")

    assert len(layers.list("c1", service_name="parcels")) == 1
    assert layers.list_page("c1").total == 1
    assert layers.publish("c1", pub_req, idempotency_key="k1").storage_layer_id == 3
    assert layers.enable("c1", 3, service_name="parcels").storage_layer_id == 3
    assert layers.disable("c1", 3).storage_layer_id == 3
    assert len(layers.enable_service("c1", service_name="parcels")) == 1
    assert len(layers.disable_service("c1")) == 1
    assert layers.discover_tables("c1").tables == []
    assert layers.get_style(3).drawing_info == {"renderer": {}}
    assert layers.update_style(3, style_req).drawing_info == {"renderer": {}}
    assert layers.export(export_req).bytes_written == 2

    assert transport.calls[2][2]["headers"] == {"Idempotency-Key": "k1"}
    assert transport.calls[3][2]["json_body"] == {"enabled": True}
    assert transport.calls[3][2]["params"] == {"serviceName": "parcels"}
    assert transport.calls[4][2]["json_body"] == {"enabled": False}
    assert transport.calls[5][2]["json_body"] == {"enabled": True}
    assert transport.calls[6][2]["json_body"] == {"enabled": False}


def _make_ops_transport() -> _RecordingSyncTransport:
    def _respond(method: str, path: str, _kwargs: dict[str, Any]) -> Any:
        if path == "/api/v1/admin/connections" and method == "GET":
            return [_CONN_SUMMARY]
        if path == "/api/v1/admin/connections/c1" and method == "GET":
            return _CONN_DETAIL
        if path.endswith("/test"):
            return {"connectionId": "c1", "connectionName": "pg", "isHealthy": True, "message": "ok", "testedAt": None}
        if path.endswith("/encryption/validate"):
            return {"isValid": True, "currentKeyVersion": 1, "validatedAt": None, "message": "ok"}
        if path.endswith("/encryption/rotate-key"):
            return {"previousKeyVersion": 1, "newKeyVersion": 2, "rotatedAt": None, "message": "ok"}
        if path == "/api/v1/admin/proposals":
            return {"proposals": [_PROPOSAL]}
        if "/proposals/" in path:
            return _PROPOSAL
        if path.endswith("/style"):
            return {"mapLibreStyle": None, "drawingInfo": {}}
        return _CONN_SUMMARY

    def _raw(method: str, path: str, _kwargs: dict[str, Any]) -> httpx.Response:
        if path.startswith("/api/v1/admin/folders") or path.endswith("/folder"):
            data: Any = [_FOLDER] if (path == "/api/v1/admin/folders" and method == "GET") else _FOLDER
            return httpx.Response(200, headers={"ETag": '"v2"'}, json={"success": True, "data": data})
        if path == "/ogc/styles":
            return httpx.Response(200, json={"styles": []})
        if path.endswith("/metadata"):
            return httpx.Response(200, json={"id": "roads"})
        if path.startswith("/ogc/styles/"):
            return httpx.Response(200, headers={"content-type": "application/vnd.mapbox.style+json"}, text='{"version":8}')
        return httpx.Response(204)

    return _RecordingSyncTransport(_respond, raw_responder=_raw)


def test_sync_connections_and_folders_against_narrow_transport() -> None:
    transport = _make_ops_transport()
    create_req = CreateSecureConnectionRequest(
        name="pg", host="db.internal", port=5432, database_name="gis", username="u", password="p"
    )
    connections = AdminConnectionsClient(transport)
    assert len(connections.list()) == 1
    assert connections.get("c1").connection_id == "c1"
    assert connections.create(create_req).connection_id == "c1"
    assert connections.test_draft(create_req).is_healthy is True
    assert connections.update("c1", UpdateSecureConnectionRequest(host="db2.internal")).connection_id == "c1"
    assert connections.test("c1").is_healthy is True
    connections.delete("c1")
    assert connections.validate_encryption().is_valid is True
    assert connections.rotate_encryption_key().new_key_version == 2

    folders = AdminFoldersClient(transport)
    listed, etag = folders.list(namespace="default")
    assert len(listed) == 1 and etag == '"v2"'
    assert folders.create("ops", if_match='"v1"', title="Ops")[0].metadata.name == "ops"
    assert folders.update("f1", if_match='"v1"', name="ops2")[0].metadata.id == "f1"
    assert folders.delete("f1", if_match='"v2"') == '"v2"'
    assert folders.move_service("parcels", "f1", if_match='"v2"') == '"v2"'


def test_sync_styles_and_proposals_against_narrow_transport() -> None:
    transport = _make_ops_transport()
    style_req = LayerStyleUpdateRequest(drawing_info={"renderer": {}})

    styles = AdminStylesClient(transport)
    assert styles.list().styles == []
    assert styles.get_stylesheet("roads").style_id == "roads"
    assert styles.get_metadata("roads").style_id == "roads"
    styles.update("roads", {"version": 8}, strict=True)
    assert styles.get_layer_style(1).drawing_info == {}
    assert styles.update_layer_style(1, style_req).drawing_info == {}

    proposals = AdminProposalsClient(transport)
    assert len(proposals.list(status="pending")) == 1
    assert proposals.get("p1").proposal_id == "p1"
    assert proposals.approve("p1").proposal_id == "p1"
    assert proposals.reject("p1", "not ready").proposal_id == "p1"


def test_async_subclients_run_against_narrow_transport() -> None:
    async def _run() -> None:
        def _respond(method: str, path: str, _kwargs: dict[str, Any]) -> Any:
            if path == "/api/v1/admin/services/":
                return {"items": [_SERVICE_SUMMARY], "page": 1, "pageSize": 100, "total": 1}
            if path.endswith("/layers/enabled"):
                return [_LAYER_SUMMARY]
            if "/layers/" in path:
                return _LAYER_SUMMARY
            if "/connections/" in path:
                return _CONN_DETAIL
            if "/proposals/" in path:
                return _PROPOSAL
            return {}

        def _raw(_method: str, path: str, _kwargs: dict[str, Any]) -> httpx.Response:
            if path == "/api/v1/admin/folders":
                return httpx.Response(200, headers={"ETag": '"e1"'}, json={"success": True, "data": []})
            if path.endswith("/metadata"):
                return httpx.Response(200, json={"id": "roads"})
            return httpx.Response(200, json={})

        transport = _RecordingAsyncTransport(_respond, raw_responder=_raw)
        assert len(await AsyncAdminServicesClient(transport).list()) == 1
        assert (await AsyncAdminLayersClient(transport).enable("c1", 2)).storage_layer_id == 3
        assert len(await AsyncAdminLayersClient(transport).disable_service("c1")) == 1
        assert (await AsyncAdminConnectionsClient(transport).get("c1")).connection_id == "c1"
        assert (await AsyncAdminFoldersClient(transport).list()) == ([], '"e1"')
        assert (await AsyncAdminStylesClient(transport).get_metadata("roads")).style_id == "roads"
        assert (await AsyncAdminProposalsClient(transport).approve("p1")).proposal_id == "p1"
        assert (await AsyncAdminProposalsClient(transport).reject("p1", "no")).proposal_id == "p1"

    asyncio.run(_run())


def test_with_options_propagates_timeout_through_subclients_and_flat_facade() -> None:
    seen_timeouts: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_timeouts.append(dict(request.extensions.get("timeout", {})))
        payload = {"items": [], "page": 1, "pageSize": 100, "total": 0}
        return httpx.Response(200, content=json.dumps({"success": True, "data": payload}))

    with HonuaAdminClient("https://admin.example.com", transport=httpx.MockTransport(_handler)) as admin:
        cloned = admin.with_options(timeout=45.0)
        assert cloned.services.list() == []
        assert cloned.list_services() == []

    assert len(seen_timeouts) == 2
    assert seen_timeouts[0]["read"] == pytest.approx(45.0)
    assert seen_timeouts[1]["read"] == pytest.approx(45.0)


@pytest.mark.parametrize(
    ("sync_cls", "async_cls"),
    [
        (AdminServicesClient, AsyncAdminServicesClient),
        (AdminLayersClient, AsyncAdminLayersClient),
        (AdminFoldersClient, AsyncAdminFoldersClient),
        (AdminConnectionsClient, AsyncAdminConnectionsClient),
        (AdminStylesClient, AsyncAdminStylesClient),
        (AdminProposalsClient, AsyncAdminProposalsClient),
    ],
)
def test_sync_and_async_domain_subclients_keep_method_parity(sync_cls: type[Any], async_cls: type[Any]) -> None:
    sync_methods = {
        name: str(inspect.signature(fn))
        for name, fn in inspect.getmembers(sync_cls, predicate=inspect.isfunction)
        if not name.startswith("_")
    }
    async_methods = {
        name: str(inspect.signature(fn))
        for name, fn in inspect.getmembers(async_cls, predicate=inspect.isfunction)
        if not name.startswith("_")
    }
    assert sync_methods == async_methods
