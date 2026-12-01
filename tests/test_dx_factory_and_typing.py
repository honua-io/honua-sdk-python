"""Unit tests for DX factories, naming parity, Source.schema LSP, and return typing."""

from __future__ import annotations

import inspect
import json

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    HonuaCapabilityNotSupportedError,
    HonuaClient,
    Result,
    SourceDescriptor,
    SourceLocator,
    _http,
)
from honua_sdk.http import warn_deprecated_bearer_token
from honua_sdk.protocols import AsyncZarrClient, ZarrClient
from honua_sdk.realtime import (
    WS_CLOSE_NORMAL,
    AsyncFeatureStreamClient,
    StreamStatusEvent,
    SubscriptionFilter,
    WebSocketClosedError,
    WebSocketConnectRequest,
)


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


@pytest.mark.anyio
async def test_async_client_feature_stream_preserves_or_rejects_external_client_auth() -> None:
    captured: list[WebSocketConnectRequest] = []

    async def factory(request: WebSocketConnectRequest) -> _FakeWs:
        captured.append(request)
        return _FakeWs([])

    async with httpx.AsyncClient(
        base_url="https://demo.honua.io",
        headers={"Authorization": "Bearer ext-token", "X-API-Key": "ext-key"},
        transport=httpx.MockTransport(lambda _req: httpx.Response(200)),
    ) as external:
        async with AsyncHonuaClient("https://demo.honua.io", client=external) as client:
            stream = client.feature_stream(connection_factory=factory)
            async with stream:
                _ = [event async for event in stream]

    assert captured[0].headers["Authorization"] == "Bearer ext-token"
    assert captured[0].headers["X-API-Key"] == "ext-key"

    async with httpx.AsyncClient(
        base_url="https://demo.honua.io",
        auth=httpx.BasicAuth("alice", "pw"),
        transport=httpx.MockTransport(lambda _req: httpx.Response(200)),
    ) as custom_auth_client:
        async with AsyncHonuaClient("https://demo.honua.io", client=custom_auth_client) as client:
            with pytest.raises(ValueError, match="custom httpx\\.Auth"):
                client.feature_stream(connection_factory=factory)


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
