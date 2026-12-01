"""Tests for connect/async_connect, fluent layer/collection, to_geodataframe(format=...), and Portal->Source."""

from __future__ import annotations

import sys
import types
from typing import Any

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    HonuaAuthError,
    HonuaClient,
    HonuaHttpError,
    ServiceAddress,
    async_connect,
    connect,
)
from honua_sdk.compat import (
    AsyncHonuaPortalClient,
    HonuaPortalClient,
    PortalClientConfig,
    PortalItem,
)
from honua_sdk.connect import _normalize_connect_url


def test_normalize_connect_url_strips_canonical_suffixes_and_preserves_prefix() -> None:
    assert _normalize_connect_url("https://demo.honua.io/") == "https://demo.honua.io"
    assert (
        _normalize_connect_url("https://demo.honua.io/rest/services/maui-zoning/FeatureServer/2")
        == "https://demo.honua.io"
    )
    assert (
        _normalize_connect_url("https://gis.example.com/honua/rest/services/Folder/Parcels/MapServer")
        == "https://gis.example.com/honua"
    )
    assert _normalize_connect_url("https://demo.honua.io/ogc/features/collections/2") == "https://demo.honua.io"
    assert _normalize_connect_url("https://demo.honua.io/api/v1/capabilities/manifest") == "https://demo.honua.io"

    with pytest.raises(ValueError, match="non-empty"):
        _normalize_connect_url("   ")
    with pytest.raises(ValueError, match="http:// or https://"):
        _normalize_connect_url("ftp://demo.honua.io")
    with pytest.raises(ValueError, match="query parameters or fragments"):
        _normalize_connect_url("https://demo.honua.io?foo=bar")
    with pytest.raises(ValueError, match="must not embed credentials") as exc_info:
        _normalize_connect_url("https://alice:top-secret@demo.honua.io")
    assert "top-secret" not in str(exc_info.value)


def test_connect_probes_capabilities_and_preserves_on_with_options() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/capabilities"
        return httpx.Response(
            200,
            json={
                "serverVersion": "2026.1.0",
                "releaseChannel": "stable",
                "protocols": ["geoservices-feature-service", "ogc-features", "grpc"],
                "features": {"geoarrow": True},
                "endpoints": {"grpc": "demo.honua.io:8081"},
            },
        )

    with connect("https://demo.honua.io/rest/services/maui/FeatureServer/0", transport=httpx.MockTransport(handler)) as client:
        caps = client.discovered_capabilities
        assert caps is not None
        assert caps.server_version == "2026.1.0"
        assert caps.supports("grpc")
        assert caps.supports("geoarrow")
        assert client._default_grpc_target == "demo.honua.io:8081"

        cloned_shared = client.with_options(timeout=60.0)
        assert cloned_shared.discovered_capabilities is caps
        cloned_tight = client.with_options(timeout=5.0)
        assert cloned_tight.discovered_capabilities is caps
        assert cloned_tight._default_grpc_target == "demo.honua.io:8081"
        cloned_tight.close()

        other_host = client.with_options(base_url="https://other.honua.io")
        assert other_host.discovered_capabilities is None
        other_host.close()


def test_connect_manifest_fallback_and_ogc_discovery() -> None:
    def manifest_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/capabilities":
            return httpx.Response(404)
        if request.url.path == "/api/v1/capabilities/manifest":
            return httpx.Response(
                200,
                json={
                    "serverVersion": "2026.2.0",
                    "grpcTarget": "manifest.honua.io:8081",
                    "capabilities": [
                        "ogc-features",
                        {"key": "serve.grpc", "enabled": True},
                        {"key": "disabled.cap", "enabled": False},
                    ],
                },
            )
        return httpx.Response(404)

    with connect("https://manifest.honua.io", transport=httpx.MockTransport(manifest_handler)) as client:
        assert client.discovered_capabilities is not None
        assert client.discovered_capabilities.server_version == "2026.2.0"
        assert client.discovered_capabilities.supports("ogc-features")
        assert client._default_grpc_target == "manifest.honua.io:8081"

    def discovery_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/healthz/ready":
            return httpx.Response(200, json={"version": "2025.9.0"})
        if request.url.path == "/rest/services":
            return httpx.Response(200, json={"services": [{"name": "maui", "type": "FeatureServer"}]})
        if request.url.path == "/ogc/features":
            return httpx.Response(200, json={"title": "Honua OGC Features", "links": []})
        return httpx.Response(404)

    with connect("https://legacy.honua.io", transport=httpx.MockTransport(discovery_handler), grpc_target="legacy.honua.io:9090") as client:
        assert client.discovered_capabilities is not None
        assert client.discovered_capabilities.supports("ogc-features")
        assert client.discovered_capabilities.supports("featureserver")
        assert client._default_grpc_target == "legacy.honua.io:9090"


def test_connect_closes_client_and_propagates_auth_and_unexpected_kwargs() -> None:
    with pytest.raises(TypeError, match="unexpected keyword argument 'bogus'"):
        connect("https://demo.honua.io", bogus=True)  # type: ignore[call-overload]

    def unauthorized(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "Invalid API key"})

    with pytest.raises(HonuaAuthError):
        connect("https://demo.honua.io", api_key="bad-key", transport=httpx.MockTransport(unauthorized))


@pytest.mark.anyio
async def test_async_connect_capabilities_manifest_fallback_and_auth_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/capabilities":
            return httpx.Response(404)
        if request.url.path == "/api/v1/capabilities/manifest":
            return httpx.Response(404)
        if request.url.path == "/healthz/ready":
            return httpx.Response(200, json={"serverVersion": "2026.1.0"})
        if request.url.path == "/ogc/features":
            return httpx.Response(200, json={"title": "OGC"})
        return httpx.Response(404)

    async with await async_connect("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        assert client.discovered_capabilities is not None
        assert client.discovered_capabilities.supports("ogc-features")

    def manifest_ok(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/capabilities/manifest":
            return httpx.Response(200, json={"serverVersion": "2026.3.0", "protocols": ["grpc"]})
        return httpx.Response(404)

    async with await async_connect("https://demo.honua.io", transport=httpx.MockTransport(manifest_ok)) as client:
        assert client.discovered_capabilities is not None
        assert client.discovered_capabilities.supports("grpc")

    def caps_ok(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"serverVersion": "2026.4.0", "protocols": ["stac"]})

    async with await async_connect("https://demo.honua.io", transport=httpx.MockTransport(caps_ok)) as client:
        assert client.discovered_capabilities is not None
        assert client.discovered_capabilities.supports("stac")

    def err_500(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"detail": "boom"})

    with pytest.raises(HonuaHttpError):
        await async_connect("https://demo.honua.io", max_retries=0, transport=httpx.MockTransport(err_500))


def test_fluent_layer_source_queries_and_options() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/services/maui-zoning/FeatureServer/2/query":
            return httpx.Response(
                200,
                json={
                    "features": [{"attributes": {"OBJECTID": 1, "island": "Maui"}, "geometry": {"x": -156.5, "y": 20.8}}],
                    "spatialReference": {"wkid": 4326},
                },
            )
        return httpx.Response(404)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        src = client.layer("maui-zoning", 2)
        assert src.id == "maui-zoning"
        assert src.protocol_id == "geoservices-feature-service"
        assert src.descriptor.locator.layer_id == 2
        res = src.query(where="island = 'Maui'")
        assert len(res.features) == 1
        assert res.features[0].properties["island"] == "Maui"

        addr_src = client.layer(ServiceAddress("/rest/services/Folder/Parcels/FeatureServer"), 3)
        assert addr_src.id == "Folder/Parcels"
        assert addr_src.descriptor.locator.url == "/rest/services/Folder/Parcels/FeatureServer"
        assert addr_src.descriptor.locator.layer_id == 3

        grpc_src = client.layer("maui-zoning", 2, transport="grpc", grpc_target="demo.honua.io:8081")
        assert grpc_src.protocol_id == "grpc"
        assert grpc_src.descriptor.raw["grpc_target"] == "demo.honua.io:8081"

        with pytest.raises(ValueError, match="either 'protocol' or 'transport'"):
            client.layer("maui-zoning", 2, protocol="grpc", transport="grpc")
        with pytest.raises(TypeError, match="unexpected keyword argument 'bad'"):
            client.layer("maui-zoning", 2, bad=1)  # type: ignore[call-overload]


def test_fluent_collection_source_queries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ogc/features/collections/buildings/items":
            return httpx.Response(
                200,
                json={
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "type": "Feature",
                            "id": "b-1",
                            "properties": {"height": 12},
                            "geometry": {"type": "Point", "coordinates": [-156.5, 20.8]},
                        }
                    ],
                },
            )
        return httpx.Response(404)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        coll = client.collection("buildings")
        assert coll.protocol_id == "ogc-features"
        coll_res = coll.query(limit=10)
        assert len(coll_res.features) == 1
        assert coll_res.features[0].id == "b-1"


@pytest.mark.anyio
async def test_fluent_layer_and_collection_async() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ogc/features/collections/2/items":
            return httpx.Response(200, json={"type": "FeatureCollection", "features": []})
        return httpx.Response(200, json={"features": []})

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        res = await client.layer("maui-zoning", 2).query(where="1=1")
        assert res.features == ()
        coll_res = await client.collection("2").query()
        assert coll_res.features == ()


def test_source_to_geodataframe_format_auto_fallback_and_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        fmt = request.url.params.get("f", "")
        calls.append(fmt)
        if fmt == "arrow":
            return httpx.Response(406, json={"detail": "arrow unsupported"})
        return httpx.Response(
            200,
            json={"features": [{"attributes": {"OBJECTID": 1, "name": "Lot A"}}]},
        )

    fake_pa = types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setattr("honua_sdk.models._query.Result.to_geodataframe", lambda self, **kw: {"rows": len(self.features)})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        src = client.layer("parcels", 0)
        out = src.to_geodataframe(where="1=1", format="auto")
        assert out == {"rows": 1}
        assert calls == ["arrow", "json"]

        out_json = src.to_geodataframe(where="1=1", format="json")
        assert out_json == {"rows": 1}

        with pytest.raises(ValueError, match="either 'format' or 'source'"):
            src.to_geodataframe(format="arrow", source="arrow")


@pytest.mark.anyio
async def test_async_source_to_geodataframe_format_auto_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        fmt = request.url.params.get("f", "")
        calls.append(fmt)
        if fmt == "arrow":
            return httpx.Response(406, json={"detail": "arrow unsupported"})
        return httpx.Response(200, json={"features": [{"attributes": {"OBJECTID": 1}}]})

    monkeypatch.setitem(sys.modules, "pyarrow", types.SimpleNamespace())
    monkeypatch.setattr("honua_sdk.models._query.Result.to_geodataframe", lambda self, **kw: {"rows": len(self.features)})

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        src = client.layer("parcels", 0)
        out = await src.to_geodataframe(where="1=1", format="auto")
        assert out == {"rows": 1}
        assert calls == ["arrow", "json"]


def test_portal_feature_service_layer_propagates_bearer_token() -> None:
    captured_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/services/Parcels/FeatureServer/2/query":
            captured_auth.append(request.headers.get("authorization"))
            return httpx.Response(
                200,
                json={"features": [{"attributes": {"OBJECTID": 7, "zone": "R1"}}]},
            )
        return httpx.Response(404)

    item = PortalItem(
        id="item-1",
        title="Parcels",
        type="Feature Service",
        url="https://honua.example/rest/services/Parcels/FeatureServer",
    )
    cfg = PortalClientConfig(transport=httpx.MockTransport(handler))
    with HonuaPortalClient("https://honua.example", token="portal-secret-token", config=cfg) as portal:
        with portal.open_feature_service(item, layer_id=2) as opened:
            src = opened.layer()
            assert src.descriptor.locator.layer_id == 2
            res = src.query(where="1=1")
            assert len(res.features) == 1
            assert res.features[0].properties["zone"] == "R1"
            assert captured_auth == ["Bearer portal-secret-token"]

            explicit = opened.layer(5)
            assert explicit.descriptor.locator.layer_id == 5


@pytest.mark.anyio
async def test_async_portal_feature_service_layer_propagates_bearer_token() -> None:
    captured_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/services/Parcels/FeatureServer/0/query":
            captured_auth.append(request.headers.get("authorization"))
            return httpx.Response(
                200,
                json={"features": [{"attributes": {"OBJECTID": 9, "zone": "A1"}}]},
            )
        return httpx.Response(404)

    item = PortalItem(
        id="item-2",
        title="Parcels",
        type="Feature Service",
        url="https://honua.example/rest/services/Parcels/FeatureServer",
    )
    cfg = PortalClientConfig(transport=httpx.MockTransport(handler))
    async with AsyncHonuaPortalClient("https://honua.example", token="async-portal-token", config=cfg) as portal:
        async with await portal.open_feature_service(item) as opened:
            src = opened.layer(0)
            res = await src.query(where="1=1")
            assert len(res.features) == 1
            assert res.features[0].properties["zone"] == "A1"
            assert captured_auth == ["Bearer async-portal-token"]
