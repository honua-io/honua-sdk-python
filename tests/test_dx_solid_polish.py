"""Focused unit tests for DX, factory parity, SOLID boundaries, and native agent_tools."""

from __future__ import annotations

import inspect
import json
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from typing import Any

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    DataPlaneCapabilities,
    HonuaCapabilityNotSupportedError,
    HonuaClient,
    Result,
    SourceDescriptor,
    SourceLocator,
    _http,
)
from honua_sdk._client_protocol import SupportsAsyncStream, SupportsSyncStream
from honua_sdk._grpc_pool import GrpcPoolBinding, get_or_create_grpc_pool, pop_owned_grpc_pool
from honua_sdk.agent_tools import AgentSafetyPolicy, HonuaAgentToolkit, ToolkitOptions
from honua_sdk.grpc import Feature as GrpcFeature
from honua_sdk.grpc import FieldDefinition, FieldType, GeometryType, QueryFeaturesResponse, SpatialReference
from honua_sdk.http import warn_deprecated_bearer_token
from honua_sdk.protocols import (
    AsyncStaticMapClient,
    AsyncZarrClient,
    HonuaZarrStore,
    StaticMapCenter,
    StaticMapClient,
    StaticMapRequest,
    ZarrClient,
)
from honua_sdk.realtime import (
    WS_CLOSE_NORMAL,
    AsyncFeatureStreamClient,
    StreamStatusEvent,
    SubscriptionFilter,
    WebSocketClosedError,
    WebSocketConnectRequest,
)
from honua_sdk.source import AsyncSourceClientProtocol, SourceClientProtocol


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _FakeWs:
    def __init__(self, frames: list[str]) -> None:
        self._frames = list(frames)
        self.closed = False

    async def send(self, data: str) -> None:
        _ = data

    async def recv(self) -> str:
        if not self._frames:
            raise WebSocketClosedError(WS_CLOSE_NORMAL, "eof")
        return self._frames.pop(0)

    async def close(self, code: int = WS_CLOSE_NORMAL, reason: str = "") -> None:
        _ = code, reason
        self.closed = True


@pytest.mark.anyio
async def test_async_client_feature_stream_factory_wires_auth_and_subscription() -> None:
    captured: list[WebSocketConnectRequest] = []

    async def factory(request: WebSocketConnectRequest) -> _FakeWs:
        captured.append(request)
        return _FakeWs(
            [json.dumps({"type": "status", "sessionId": "sess-1", "status": "connected"})]
        )

    assert not hasattr(HonuaClient, "feature_stream")
    sub = SubscriptionFilter(service_id="parcels", layer_ids=(0,))

    async with AsyncHonuaClient(
        "https://demo.honua.io",
        bearer_token="secret-token",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200)),
    ) as client:
        stream = client.feature_stream(
            sub,
            client_label="py-test",
            extra_headers={"X-Custom": "1"},
            connection_factory=factory,
        )
        assert isinstance(stream, AsyncFeatureStreamClient)
        async with stream:
            events = [event async for event in stream]

    assert len(captured) == 1
    assert captured[0].headers["Authorization"] == "Bearer secret-token"
    assert captured[0].headers["X-Custom"] == "1"
    assert "serviceId=parcels" in captured[0].url
    assert "clientLabel=py-test" in captured[0].url
    assert isinstance(events[0], StreamStatusEvent)
    assert events[0].session_id == "sess-1"


def test_ogc_query_h3_alias_sync() -> None:
    payload = {
        "type": "FeatureCollection",
        "numberReturned": 1,
        "features": [{"type": "Feature", "geometry": None, "properties": {"cellIndex": "85283473fffffff", "count": 4}}],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/ogc/features/collections/incidents/h3"
        assert request.url.params["resolution"] == "6"
        return httpx.Response(200, json=payload)

    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        res1 = client.ogc_features().query_h3("incidents", 6)
        res2 = client.ogc_features().collection("incidents").query_h3(6)

    assert res1.cells[0].cell_index == "85283473fffffff"
    assert res2.cells[0].count == 4


@pytest.mark.anyio
async def test_ogc_query_h3_alias_async() -> None:
    payload = {
        "type": "FeatureCollection",
        "numberReturned": 1,
        "features": [{"type": "Feature", "geometry": None, "properties": {"cellIndex": "85283473fffffff", "count": 9}}],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/ogc/features/collections/parcels/h3"
        return httpx.Response(200, json=payload)

    async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        res1 = await client.ogc_features().query_h3("parcels", 5)
        res2 = await client.ogc_features().collection("parcels").query_h3(5)

    assert res1.cells[0].count == 9
    assert res2.resolution == 5


def test_dead_bearer_warning_removed_from_internal_http_and_compat_shim_kept() -> None:
    assert not hasattr(_http, "_warn_deprecated_bearer_token")
    warn_deprecated_bearer_token("tok")


def test_source_client_protocols_require_grpc_and_columnar_methods() -> None:
    with HonuaClient("https://example.test", transport=httpx.MockTransport(lambda _r: httpx.Response(200))) as client:
        assert isinstance(client, SourceClientProtocol)
        assert isinstance(client, SupportsSyncStream)
        assert str(client.base_url).rstrip("/") == "https://example.test"
        assert client.default_grpc_target is None

    class _MissingGrpc:
        def query(self, *a: Any, **kw: Any) -> Any: ...
        def iter_query(self, *a: Any, **kw: Any) -> Any: ...
        def apply_edits_result(self, *a: Any, **kw: Any) -> Any: ...
        def feature_server(self, *a: Any) -> Any: ...
        def map_server(self, *a: Any) -> Any: ...
        def image_server(self, *a: Any) -> Any: ...
        def geometry_server(self) -> Any: ...
        def ogc_features(self) -> Any: ...
        def ogc_tiles(self) -> Any: ...
        def ogc_maps(self) -> Any: ...
        def stac(self) -> Any: ...
        def wfs(self) -> Any: ...
        def wms(self, *a: Any) -> Any: ...
        def wmts(self, *a: Any) -> Any: ...
        def odata(self) -> Any: ...

    assert not isinstance(_MissingGrpc(), SourceClientProtocol)


@pytest.mark.anyio
async def test_async_source_client_protocol_and_stream_protocol() -> None:
    async with AsyncHonuaClient(
        "https://example.test", transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as client:
        assert isinstance(client, AsyncSourceClientProtocol)
        assert isinstance(client, SupportsAsyncStream)
        assert str(client.base_url).rstrip("/") == "https://example.test"


def test_source_schema_routes_ogc_queryables_and_rejects_unsupported_protocols_sync() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/ogc/features/collections/parcels/queryables"
        return httpx.Response(
            200,
            json={
                "title": "Maui Parcels",
                "type": "object",
                "properties": {
                    "tmk": {"type": "string"},
                    "acres": {"type": "number"},
                },
            },
        )

    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        ogc_schema = client.collection("parcels").schema()
        assert ogc_schema.name == "Maui Parcels"
        assert ogc_schema.field_names == ("tmk", "acres")

        for protocol, locator in (
            ("stac", SourceLocator(collection_id="imagery")),
            ("odata", SourceLocator(entity_set="Features")),
            ("wms", SourceLocator(service_id="basemap")),
        ):
            src = client.source(SourceDescriptor(id=f"src-{protocol}", protocol=protocol, locator=locator))
            with pytest.raises(HonuaCapabilityNotSupportedError) as exc_info:
                src.schema()
            assert exc_info.value.capability == "schema"
            assert exc_info.value.protocol == protocol


@pytest.mark.anyio
async def test_source_schema_routes_ogc_queryables_and_rejects_unsupported_protocols_async() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/ogc/features/collections/parcels/queryables"
        return httpx.Response(200, json={"properties": {"zone": {"type": "string"}}})

    async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        ogc_schema = await client.collection("parcels").schema()
        assert ogc_schema.name == "parcels"
        assert ogc_schema.field_names == ("zone",)

        stac_src = client.source(
            SourceDescriptor(id="imagery", protocol="stac", locator=SourceLocator(collection_id="imagery"))
        )
        with pytest.raises(HonuaCapabilityNotSupportedError) as exc_info:
            await stac_src.schema()
        assert exc_info.value.capability == "schema"
        assert exc_info.value.protocol == "stac"


class _ProtocolOnlySyncStreamHost:
    """Custom host implementing SupportsSyncStream with NO private ``_client`` attribute."""

    def __init__(self, handler: Any) -> None:
        self._base_url = httpx.URL("https://stream-host.test")
        self._handler = handler
        self.stream_calls = 0

    def _request_json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        raise AssertionError("Expected stream_request(), not buffered _request()")

    @contextmanager
    def stream_request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        follow_redirects: bool | None = None,
        extensions: Mapping[str, Any] | None = None,
    ) -> Iterator[httpx.Response]:
        _ = timeout, extra_headers, follow_redirects, extensions
        self.stream_calls += 1
        req = httpx.Request(method, self._base_url.join(path), params=params, headers=headers)
        yield self._handler(req)


class _ProtocolOnlyAsyncStreamHost:
    """Custom async host implementing SupportsAsyncStream with NO private ``_client`` attribute."""

    def __init__(self, handler: Any) -> None:
        self._base_url = httpx.URL("https://stream-host.test")
        self._handler = handler
        self.stream_calls = 0

    async def _request_json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        raise AssertionError("Expected stream_request(), not buffered _request()")

    @asynccontextmanager
    async def stream_request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        follow_redirects: bool | None = None,
        extensions: Mapping[str, Any] | None = None,
    ) -> AsyncIterator[httpx.Response]:
        _ = timeout, extra_headers, follow_redirects, extensions
        self.stream_calls += 1
        req = httpx.Request(method, self._base_url.join(path), params=params, headers=headers)
        yield self._handler(req)


def test_static_map_and_zarr_use_stream_request_protocol_without_private_client_snooping() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.startswith("/static"):
            return httpx.Response(200, content=b"\x89PNG\r\n", headers={"content-type": "image/png"}, request=req)
        if req.headers.get("range") == "bytes=0-3":
            return httpx.Response(206, content=b"ABCD", request=req)
        return httpx.Response(200, content=b"ABCDEFGH", request=req)

    host = _ProtocolOnlySyncStreamHost(handler)
    assert not hasattr(host, "_client")
    assert isinstance(host, SupportsSyncStream)

    img = StaticMapClient(host).fetch(
        StaticMapRequest(service_id="basemap", center=StaticMapCenter(lon=-156.5, lat=20.8, zoom=10))
    )
    assert img.content == b"\x89PNG\r\n"

    store = HonuaZarrStore(ZarrClient(host), "/zarr/demo")
    assert store.read_bytes("c/0", byte_range=(0, 4)) == b"ABCD"
    assert host.stream_calls == 2


@pytest.mark.anyio
async def test_async_static_map_and_zarr_use_stream_request_protocol_without_private_client_snooping() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.startswith("/static"):
            return httpx.Response(200, content=b"\x89PNG\r\n", headers={"content-type": "image/png"}, request=req)
        if req.headers.get("range") == "bytes=0-3":
            return httpx.Response(206, content=b"WXYZ", request=req)
        return httpx.Response(200, content=b"WXYZ1234", request=req)

    host = _ProtocolOnlyAsyncStreamHost(handler)
    assert not hasattr(host, "_client")
    assert isinstance(host, SupportsAsyncStream)

    img = await AsyncStaticMapClient(host).fetch(
        StaticMapRequest(service_id="basemap", center=StaticMapCenter(lon=-156.5, lat=20.8, zoom=10))
    )
    assert img.content == b"\x89PNG\r\n"

    store = HonuaZarrStore(AsyncZarrClient(host), "/zarr/demo")
    assert await store.aread_bytes("c/0", byte_range=(0, 4)) == b"WXYZ"
    assert host.stream_calls == 2


def test_grpc_pool_binding_without_scope_falls_back_to_owner() -> None:
    class _Owner:
        pass

    owner = _Owner()
    binding = GrpcPoolBinding(owner=owner, scope=None, owns_scope=True)
    pool = get_or_create_grpc_pool(binding)
    assert get_or_create_grpc_pool(binding) is pool
    assert pop_owned_grpc_pool(binding) is pool
    assert pop_owned_grpc_pool(binding) is None


def _fake_grpc_query_response() -> QueryFeaturesResponse:
    return QueryFeaturesResponse(
        object_id_field_name="OBJECTID",
        geometry_type=GeometryType.POINT,
        spatial_reference=SpatialReference(wkid=4326),
        fields=[FieldDefinition(name="OBJECTID", field_type=FieldType.INTEGER, nullable=False)],
        features=[
            GrpcFeature(id=1, attributes={"OBJECTID": 1, "name": "Alpha", "api_key": "secret"}, geometry={"x": 1.0, "y": 2.0}),
            GrpcFeature(id=2, attributes={"OBJECTID": 2, "name": "Beta"}, geometry={"x": 3.0, "y": 4.0}),
            GrpcFeature(id=3, attributes={"OBJECTID": 3, "name": "Gamma"}, geometry={"x": 5.0, "y": 6.0}),
        ],
        exceeded_transfer_limit=False,
        count=3,
    )


def test_agent_tools_routes_query_and_describe_over_grpc_when_discovered(monkeypatch: pytest.MonkeyPatch) -> None:
    grpc_calls: list[Any] = []

    class _FakeSyncGrpc:
        def __enter__(self) -> _FakeSyncGrpc:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def query_features(self, req: Any) -> QueryFeaturesResponse:
            grpc_calls.append(req)
            return _fake_grpc_query_response()

    def fail_http(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected REST call {request.url} when gRPC capability is discovered")

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(fail_http)) as client:
        client._discovered_capabilities = DataPlaneCapabilities(protocols=frozenset({"grpc"}))
        monkeypatch.setattr(client, "grpc", lambda **_kw: _FakeSyncGrpc())

        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=AgentSafetyPolicy(max_features=2)))
        q_res = toolkit.invoke(
            "honua_query_features",
            {"service_id": "parcels", "layer_id": 0, "return_geometry": True, "limit": 5},
        )
        assert q_res.ok is True
        assert q_res.metadata["truncated"] is True
        assert q_res.data["protocol"] == "grpc"
        assert len(q_res.data["features"]) == 2
        assert "api_key" not in q_res.data["features"][0]["attributes"]
        assert q_res.data["features"][0]["geometry"]["type"] == "Point"

        d_res = toolkit.invoke("honua_describe_layer", {"service_id": "parcels", "layer_id": 0})
        assert d_res.ok is True
        assert d_res.data["id"] == 0
        assert d_res.data["geometryType"] == "Point"
        assert d_res.data["srid"] == 4326
        assert d_res.data["fields"][0]["name"] == "OBJECTID"

    assert len(grpc_calls) == 2


@pytest.mark.anyio
async def test_agent_tools_async_routes_query_and_describe_over_grpc_when_discovered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grpc_calls: list[Any] = []

    class _FakeAsyncGrpc:
        async def __aenter__(self) -> _FakeAsyncGrpc:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def query_features(self, req: Any) -> QueryFeaturesResponse:
            grpc_calls.append(req)
            return _fake_grpc_query_response()

    def fail_http(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected REST call {request.url} when gRPC capability is discovered")

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(fail_http)) as client:
        client._discovered_capabilities = DataPlaneCapabilities(protocols=frozenset({"grpc"}))
        monkeypatch.setattr(client, "grpc", lambda **_kw: _FakeAsyncGrpc())

        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=AgentSafetyPolicy(max_features=2)))
        q_res = await toolkit.ainvoke("honua_query_features", {"service_id": "parcels", "layer_id": 0})
        assert q_res.ok is True
        assert q_res.data["protocol"] == "grpc"
        assert len(q_res.data["features"]) == 2

        d_res = await toolkit.ainvoke("honua_describe_layer", {"service_id": "parcels", "layer_id": 0})
        assert d_res.ok is True
        assert d_res.data["geometryType"] == "Point"

    assert len(grpc_calls) == 2


def test_typed_return_annotations_replace_any() -> None:
    result_ret = str(inspect.signature(Result.to_geodataframe).return_annotation)
    zarr_ret = str(inspect.signature(ZarrClient.to_xarray).return_annotation)
    azarr_ret = str(inspect.signature(AsyncZarrClient.to_xarray).return_annotation)

    assert "GeoDataFrame" in result_ret
    assert "Any" not in result_ret
    assert "Dataset" in zarr_ret
    assert "Any" not in zarr_ret
    assert "Dataset" in azarr_ret
    assert "Any" not in azarr_ret
