"""Tests for Wave 2 client factories, event_hooks, gRPC interceptors, frozen geometry, and module exports."""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path
from types import MappingProxyType
from typing import Any

import grpc
import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk._client_protocol import client_base_url
from honua_sdk.grpc import AsyncHonuaGrpcClient, Feature, HonuaGrpcAsyncClient, HonuaGrpcClient
from honua_sdk.protocols import (
    AsyncReplicaSyncClient,
    AsyncTerrainClient,
    AsyncVectorTileServerClient,
    AsyncVersionManagementClient,
    ReplicaSyncClient,
    TerrainClient,
    VectorTileServerClient,
    VersionManagementClient,
)
from honua_sdk.realtime import AsyncFeatureStreamClient

ROOT = Path(__file__).resolve().parents[1]


class TestWave2FactoriesAndExports:
    """Verify Wave 2 clients are wired onto HonuaClient/AsyncHonuaClient and protocols.__all__."""

    def test_sync_client_wave2_factories(self) -> None:
        transport = httpx.MockTransport(lambda _r: httpx.Response(200, json={}))
        with HonuaClient("https://example.test", transport=transport) as client:
            vm = client.version_management("parcels")
            assert isinstance(vm, VersionManagementClient)
            assert vm.service_id == "parcels"
            assert vm.path == "/rest/services/parcels/VersionManagementServer"

            rs = client.replica_sync("parcels")
            assert isinstance(rs, ReplicaSyncClient)
            assert rs.service_id == "parcels"
            assert rs.path == "/rest/services/parcels/FeatureServer"

            terrain = client.terrain()
            assert isinstance(terrain, TerrainClient)

            vt = client.vector_tiles("basemap")
            assert isinstance(vt, VectorTileServerClient)
            assert vt.service_id == "basemap"
            assert vt.path == "/rest/services/basemap/VectorTileServer"

            assert not hasattr(client, "realtime")

    @pytest.mark.anyio
    async def test_async_client_wave2_factories_and_realtime(self) -> None:
        transport = httpx.MockTransport(lambda _r: httpx.Response(200, json={}))
        async with AsyncHonuaClient("https://example.test", transport=transport) as client:
            vm = client.version_management("parcels")
            assert isinstance(vm, AsyncVersionManagementClient)
            assert vm.path == "/rest/services/parcels/VersionManagementServer"

            rs = client.replica_sync("parcels")
            assert isinstance(rs, AsyncReplicaSyncClient)
            assert rs.path == "/rest/services/parcels/FeatureServer"

            terrain = client.terrain()
            assert isinstance(terrain, AsyncTerrainClient)

            vt = client.vector_tiles("basemap")
            assert isinstance(vt, AsyncVectorTileServerClient)
            assert vt.path == "/rest/services/basemap/VectorTileServer"

            stream = client.realtime()
            assert isinstance(stream, AsyncFeatureStreamClient)

    def test_protocols_all_includes_wave2_clients(self) -> None:
        from honua_sdk import protocols

        for symbol in (
            "VersionManagementClient",
            "AsyncVersionManagementClient",
            "ReplicaSyncClient",
            "AsyncReplicaSyncClient",
            "LocalReplicaStore",
            "TerrainClient",
            "AsyncTerrainClient",
            "VectorTileServerClient",
            "AsyncVectorTileServerClient",
        ):
            assert symbol in protocols.__all__
            assert hasattr(protocols, symbol)


class TestEventHooksPassthrough:
    """Verify event_hooks passthrough and auth-hook ordering on HonuaClient / AsyncHonuaClient."""

    def test_sync_event_hooks_run_after_auth_and_preserve_on_with_options(self) -> None:
        seen_request_keys: list[str | None] = []
        seen_statuses: list[int] = []

        def on_request(request: httpx.Request) -> None:
            seen_request_keys.append(request.headers.get("X-API-Key"))

        def on_response(response: httpx.Response) -> None:
            seen_statuses.append(response.status_code)

        transport = httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ready"}))
        with HonuaClient(
            "https://example.test",
            api_key="secret-token",
            transport=transport,
            event_hooks={"request": [on_request], "response": [on_response]},
        ) as client:
            client.readiness()
            assert seen_request_keys == ["secret-token"]
            assert seen_statuses == [200]

            with client.with_options(base_url="https://other.test") as clone:
                clone.readiness()
                assert seen_request_keys == ["secret-token", "secret-token"]
                assert seen_statuses == [200, 200]

    @pytest.mark.anyio
    async def test_async_event_hooks_run_after_auth(self) -> None:
        seen_request_keys: list[str | None] = []
        seen_statuses: list[int] = []

        async def on_request(request: httpx.Request) -> None:
            seen_request_keys.append(request.headers.get("X-API-Key"))

        async def on_response(response: httpx.Response) -> None:
            seen_statuses.append(response.status_code)

        transport = httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ready"}))
        async with AsyncHonuaClient(
            "https://example.test",
            api_key="async-secret",
            transport=transport,
            event_hooks={"request": [on_request], "response": [on_response]},
        ) as client:
            await client.readiness()
            assert seen_request_keys == ["async-secret"]
            assert seen_statuses == [200]

    def test_event_hooks_validation(self) -> None:
        with pytest.raises(ValueError, match="Unsupported event_hooks key"):
            HonuaClient("https://example.test", event_hooks={"bogus": [lambda _r: None]})

        ext = httpx.Client(base_url="https://example.test")
        try:
            with pytest.raises(ValueError, match="event_hooks"):
                HonuaClient("https://example.test", client=ext, event_hooks={"request": [lambda _r: None]})
        finally:
            ext.close()


class TestGrpcInterceptorsAndFrozenGeometry:
    """Verify gRPC interceptors passthrough, AsyncHonuaGrpcClient alias, and frozen Feature.geometry."""

    def test_async_grpc_alias(self) -> None:
        assert AsyncHonuaGrpcClient is HonuaGrpcAsyncClient

    def test_sync_grpc_interceptors_wrap_channel(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}
        sentinel_channel = object()
        intercepted_channel = object()

        def fake_intercept(channel: Any, *interceptors: Any) -> Any:
            captured["channel"] = channel
            captured["interceptors"] = interceptors
            return intercepted_channel

        monkeypatch.setattr(grpc, "intercept_channel", fake_intercept)
        monkeypatch.setattr("honua_sdk.grpc._client._build_stub", lambda ch: ("stub", ch))

        interceptor = object()
        client = HonuaGrpcClient("localhost:50051", channel=sentinel_channel, interceptors=[interceptor])  # type: ignore[arg-type]
        assert captured["channel"] is sentinel_channel
        assert captured["interceptors"] == (interceptor,)
        assert client._stub == ("stub", intercepted_channel)

    def test_sync_honua_client_grpc_interceptors_tracked_for_parent_cleanup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        closed: list[str] = []

        class _FakeChannel:
            def __init__(self, label: str) -> None:
                self.label = label

            def close(self) -> None:
                closed.append(self.label)

        intercepted: list[tuple[Any, ...]] = []

        monkeypatch.setattr(grpc, "secure_channel", lambda target, creds, **kw: _FakeChannel(f"raw:{target}"))
        monkeypatch.setattr(
            grpc,
            "intercept_channel",
            lambda ch, *ints: intercepted.append(ints) or _FakeChannel(f"intercepted:{ch.label}"),
        )
        monkeypatch.setattr("honua_sdk.grpc._client._build_stub", lambda ch: ch)

        interceptor = object()
        with HonuaClient("https://example.test") as client:
            grpc_client = client.grpc(interceptors=[interceptor])
            assert intercepted == [(interceptor,)]
            assert grpc_client._owns_channel is False
            assert closed == []
        assert closed == ["intercepted:raw:example.test:443"]

    @pytest.mark.anyio
    async def test_async_honua_client_grpc_interceptors_tracked_for_parent_cleanup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        closed: list[str] = []

        class _FakeAsyncChannel:
            def __init__(self, label: str) -> None:
                self.label = label

            async def close(self) -> None:
                closed.append(self.label)

        captured: list[dict[str, Any]] = []

        def fake_secure_channel(target: str, creds: Any, **kw: Any) -> _FakeAsyncChannel:
            captured.append({"target": target, **kw})
            return _FakeAsyncChannel(f"async:{target}")

        monkeypatch.setattr(grpc.aio, "secure_channel", fake_secure_channel)
        monkeypatch.setattr("honua_sdk.grpc._client._build_stub", lambda ch: ch)

        interceptor = object()
        async with AsyncHonuaClient("https://example.test") as client:
            grpc_client = client.grpc(interceptors=[interceptor])
            assert captured[0]["interceptors"] == [interceptor]
            assert grpc_client._owns_channel is False
            assert closed == []
        assert closed == ["async:example.test:443"]

    def test_async_grpc_interceptors_forwarding_and_external_channel_rejection(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        def fake_insecure_channel(target: str, **kwargs: Any) -> Any:
            captured["target"] = target
            captured.update(kwargs)
            return object()

        monkeypatch.setattr(grpc.aio, "insecure_channel", fake_insecure_channel)
        monkeypatch.setattr("honua_sdk.grpc._client._build_stub", lambda ch: ch)

        interceptor = object()
        AsyncHonuaGrpcClient("localhost:50051", insecure=True, interceptors=[interceptor])
        assert captured["target"] == "localhost:50051"
        assert captured["interceptors"] == [interceptor]

        with pytest.raises(ValueError, match="Cannot pass `interceptors` alongside a pre-built async `channel`"):
            AsyncHonuaGrpcClient(
                "localhost:50051",
                channel=object(),  # type: ignore[arg-type]
                interceptors=[interceptor],
            )

    def test_grpc_feature_geometry_is_deeply_frozen(self) -> None:
        coords = [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]]
        geom = {"type": "Polygon", "coordinates": coords, "meta": {"srid": 4326}}
        feat = Feature(id=1, geometry=geom)

        # Mutating caller inputs must not affect the frozen feature.
        geom["type"] = "Mutated"
        coords[0][0][0] = 999.0
        geom["meta"]["srid"] = 3857  # type: ignore[index]

        assert isinstance(feat.geometry, MappingProxyType)
        assert feat.geometry["type"] == "Polygon"
        assert feat.geometry["coordinates"] == ((((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 0.0))),)
        assert isinstance(feat.geometry["meta"], MappingProxyType)
        assert feat.geometry["meta"]["srid"] == 4326

        with pytest.raises(TypeError):
            feat.geometry["type"] = "Point"  # type: ignore[index]
        with pytest.raises(TypeError):
            feat.geometry["meta"]["srid"] = 0  # type: ignore[index]

        empty_feat = Feature(id=2, geometry={})
        assert isinstance(empty_feat.geometry, MappingProxyType)
        assert empty_feat.geometry == {}

    def test_frozen_feature_geometry_preserves_embedded_spatial_reference_in_filters(self) -> None:
        import json

        from honua_sdk._geoservices_query import coerce_geometry
        from honua_sdk.grpc._proto_adapter import _extract_spatial_reference, _to_proto_geometry
        from honua_sdk.grpc._generated.geospatial.v1 import common_pb2

        feat = Feature(
            id=3,
            geometry={"x": -157.8, "y": 21.3, "spatialReference": {"wkid": 4326, "latestWkid": 4326}},
        )
        assert feat.geometry is not None
        assert isinstance(feat.geometry["spatialReference"], MappingProxyType)

        direct_sr = _extract_spatial_reference(feat.geometry, common_pb2)
        assert direct_sr is not None and direct_sr.wkid == 4326

        _proto_geom, filter_sr = _to_proto_geometry(feat.geometry)
        assert filter_sr is not None and filter_sr.wkid == 4326 and filter_sr.latest_wkid == 4326

        plain_geom, geom_type = coerce_geometry(feat.geometry)
        assert geom_type == "esriGeometryPoint"
        assert json.loads(json.dumps(plain_geom))["spatialReference"]["wkid"] == 4326


class TestModuleExportsAndExtras:
    """Verify __all__ coverage across public modules, client_base_url, and ai extra."""

    @pytest.mark.parametrize(
        "module_name",
        [
            "honua_sdk.client",
            "honua_sdk.async_client",
            "honua_sdk.cli",
            "honua_sdk.cursors",
            "honua_sdk.gp_diagnostics",
            "honua_sdk.ogc",
            "honua_sdk.raster",
            "honua_sdk.workflow",
            "honua_sdk.protocols.odata",
            "honua_sdk.protocols.ogc_extras",
            "honua_sdk.protocols.stac",
            "honua_sdk.protocols.wfs",
            "honua_sdk.protocols.wms",
            "honua_sdk.protocols.wmts",
            "honua_admin.cli",
        ],
    )
    def test_public_module_defines_valid_all(self, module_name: str) -> None:
        mod = importlib.import_module(module_name)
        exports = getattr(mod, "__all__", None)
        assert isinstance(exports, list)
        assert len(exports) > 0
        for name in exports:
            assert hasattr(mod, name), f"{module_name}.{name} listed in __all__ is missing"

    def test_client_base_url_prefers_public_property_and_falls_back(self) -> None:
        class _WithPublicUrl:
            base_url = httpx.URL("https://public.test")
            _base_url = httpx.URL("https://private.test")

        class _WithPublicStr:
            base_url = "https://public-str.test"
            _base_url = httpx.URL("https://private.test")

        class _PrivateOnly:
            _base_url = httpx.URL("https://private-only.test")

        assert client_base_url(_WithPublicUrl()) == httpx.URL("https://public.test")  # type: ignore[arg-type]
        assert client_base_url(_WithPublicStr()) == httpx.URL("https://public-str.test")  # type: ignore[arg-type]
        assert client_base_url(_PrivateOnly()) == httpx.URL("https://private-only.test")  # type: ignore[arg-type]

    def test_pyproject_declares_ai_optional_extra(self) -> None:
        pyproject = tomllib.loads((ROOT / "packages" / "honua-sdk" / "pyproject.toml").read_text(encoding="utf-8"))
        extras = pyproject["project"]["optional-dependencies"]
        assert "ai" in extras
        ai_deps = " ".join(extras["ai"])
        for pkg in ("langchain-core", "pydantic-ai", "mcp"):
            assert pkg in ai_deps
            assert pkg in " ".join(extras["all"])
