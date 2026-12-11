"""gRPC-Web transport against a real HTTP/1.1 server that refuses native gRPC, as a CDN edge does."""

from __future__ import annotations

import asyncio
import struct
import threading
from collections.abc import AsyncIterator, Iterator
from typing import Any, ClassVar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import grpc
import grpc.aio
import httpx
import pytest

from honua_sdk import HonuaClient
from honua_sdk.grpc import (
    AsyncGrpcWebChannel,
    GrpcWebChannel,
    HonuaGrpcAsyncClient,
    HonuaGrpcClient,
    QueryFeaturesRequest,
)
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as pb2
from honua_sdk.errors import HonuaGrpcError

_SERVICE = "/geospatial.v1.FeatureService"


def _frame(flags: int, payload: bytes) -> bytes:
    return struct.pack(">BI", flags, len(payload)) + payload


def _trailers(status: int, message: str = "") -> bytes:
    text = f"grpc-status: {status}\r\n"
    if message:
        text += f"grpc-message: {message}\r\n"
    return _frame(0x80, text.encode())


def _page(page_number: int, *, last: bool) -> bytes:
    page = pb2.FeaturePage(object_id_field_name="objectid", is_last_page=last)
    feature = page.features.add()
    feature.id = page_number
    return page.SerializeToString()


class _EdgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen: ClassVar[list[dict[str, str]]] = []

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("content-length", "0")))
        type(self).seen.append({name.lower(): value for name, value in self.headers.items()})
        if self.headers.get("content-type") != "application/grpc-web+proto":
            self._reply(
                426, b"", {"grpc-status": "13", "grpc-message": "Request protocol 'HTTP/1.1' is not supported."}
            )
            return
        request = pb2.QueryFeaturesRequest.FromString(body[5:])
        if self.headers.get("x-api-key") != "secret":
            self._reply(200, _trailers(16, "missing%20key"))
            return
        if self.path == f"{_SERVICE}/QueryFeatures":
            response = pb2.QueryFeaturesResponse(object_id_field_name="objectid")
            response.features.add().id = len(request.service_id)
            self._reply(200, _frame(0, response.SerializeToString()) + _trailers(0))
        elif self.path == f"{_SERVICE}/QueryFeaturesStream":
            self._reply(200, _frame(0, _page(1, last=False)) + _frame(0, _page(2, last=True)) + _trailers(0))
        else:
            self._reply(200, _trailers(12, "unknown method"))

    def _reply(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("content-type", "application/grpc-web+proto")
        self.send_header("content-length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def edge_url() -> Iterator[str]:
    _EdgeHandler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _EdgeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


_AUTH = [("x-api-key", "secret")]


def test_sync_unary_and_stream_reach_grpc_web_only_server(edge_url: str) -> None:
    request = QueryFeaturesRequest(service_id="parcels", layer_id=0)
    with (
        GrpcWebChannel(edge_url) as channel,
        HonuaGrpcClient(edge_url, channel=channel, metadata=_AUTH, timeout=5) as client,
    ):
        response = client.query_features(request)
        pages = list(client.query_features_stream(request))

    assert response.object_id_field_name == "objectid"
    assert [feature.id for feature in response.features] == [len("parcels")]
    assert [page.features[0].id for page in pages] == [1, 2]
    assert _EdgeHandler.seen[0]["x-grpc-web"] == "1"
    assert _EdgeHandler.seen[0]["grpc-timeout"] == "5000m"


def test_async_unary_and_stream_reach_grpc_web_only_server(edge_url: str) -> None:
    async def run() -> tuple[int, list[int]]:
        request = QueryFeaturesRequest(service_id="roads", layer_id=0)
        async with (
            AsyncGrpcWebChannel(edge_url) as channel,
            HonuaGrpcAsyncClient(edge_url, channel=channel, metadata=_AUTH) as client,
        ):
            response = await client.query_features(request)
            pages = [page.features[0].id async for page in client.query_features_stream(request)]
        return response.features[0].id, pages

    feature_id, pages = asyncio.run(run())

    assert feature_id == len("roads")
    assert pages == [1, 2]


def test_grpc_status_in_trailers_raises_honua_grpc_error(edge_url: str) -> None:
    with GrpcWebChannel(edge_url) as channel, HonuaGrpcClient(edge_url, channel=channel) as client:
        with pytest.raises(HonuaGrpcError) as raised:
            client.query_features(QueryFeaturesRequest(service_id="parcels", layer_id=0))

    assert raised.value.code is grpc.StatusCode.UNAUTHENTICATED
    assert "missing key" in str(raised.value)


def test_async_grpc_status_in_trailers_raises_honua_grpc_error(edge_url: str) -> None:
    async def run() -> None:
        async with AsyncGrpcWebChannel(edge_url) as channel, HonuaGrpcAsyncClient(edge_url, channel=channel) as client:
            await client.query_features(QueryFeaturesRequest(service_id="parcels", layer_id=0))

    with pytest.raises(HonuaGrpcError) as raised:
        asyncio.run(run())

    assert raised.value.code is grpc.StatusCode.UNAUTHENTICATED


def test_client_grpc_defaults_to_grpc_web_for_https_and_native_for_http() -> None:
    from honua_sdk._grpc_pool import default_grpc_transport

    assert default_grpc_transport(httpx.URL("https://honua.example.com")) == "grpc-web"
    assert default_grpc_transport(httpx.URL("http://localhost:8080")) == "grpc"


def test_client_grpc_transport_option_reaches_grpc_web_server(edge_url: str) -> None:
    with HonuaClient(edge_url, api_key="secret", allow_insecure_http=True) as client:
        grpc_client = client.grpc(transport="grpc-web")
        response = grpc_client.query_features(QueryFeaturesRequest(service_id="lakes", layer_id=0))

    assert response.features[0].id == len("lakes")


def test_grpc_web_refuses_native_only_channel_options() -> None:
    with HonuaClient(
        "https://honua.example.com", transport=httpx.MockTransport(lambda r: httpx.Response(200))
    ) as client:
        with pytest.raises(ValueError, match="native gRPC"):
            client.grpc(transport="grpc-web", interceptors=[object()])


def _closed_port_url() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _EdgeHandler)
    port = server.server_address[1]
    server.server_close()
    return f"http://127.0.0.1:{port}"


def test_unreachable_server_raises_unavailable() -> None:
    with GrpcWebChannel(_closed_port_url()) as channel, HonuaGrpcClient("closed", channel=channel) as client:
        with pytest.raises(HonuaGrpcError) as raised:
            client.query_features(QueryFeaturesRequest(service_id="parcels", layer_id=0))

    assert raised.value.code is grpc.StatusCode.UNAVAILABLE


def test_async_unreachable_server_raises_unavailable() -> None:
    async def run() -> None:
        async with (
            AsyncGrpcWebChannel(_closed_port_url()) as channel,
            HonuaGrpcAsyncClient("closed", channel=channel) as client,
        ):
            await client.query_features(QueryFeaturesRequest(service_id="parcels", layer_id=0))

    with pytest.raises(HonuaGrpcError) as raised:
        asyncio.run(run())

    assert raised.value.code is grpc.StatusCode.UNAVAILABLE


def test_metadata_cannot_replace_protocol_headers_and_binary_values_are_base64(edge_url: str) -> None:
    metadata = [*_AUTH, ("content-type", "application/grpc"), ("trace-bin", "\x01\x02")]
    with GrpcWebChannel(edge_url) as channel, HonuaGrpcClient(edge_url, channel=channel, metadata=metadata) as client:
        client.query_features(QueryFeaturesRequest(service_id="parcels", layer_id=0))

    assert _EdgeHandler.seen[0]["content-type"] == "application/grpc-web+proto"
    assert _EdgeHandler.seen[0]["trace-bin"] == "AQI="


def test_async_stream_closed_early_releases_the_response(edge_url: str) -> None:
    async def run() -> list[int]:
        request = QueryFeaturesRequest(service_id="roads", layer_id=0)
        async with (
            AsyncGrpcWebChannel(edge_url) as channel,
            HonuaGrpcAsyncClient(edge_url, channel=channel, metadata=_AUTH) as client,
        ):
            stream = client.query_features_stream(request)
            first = [page.features[0].id async for page in _take_one(stream)]
            response = await client.query_features(request)
        return [*first, response.features[0].id]

    assert asyncio.run(run()) == [1, len("roads")]


async def _take_one(stream: AsyncIterator[Any]) -> AsyncIterator[Any]:
    async for item in stream:
        yield item
        break
    await stream.aclose()  # type: ignore[attr-defined]


def test_explicit_target_keeps_native_grpc_for_https_clients() -> None:
    from honua_sdk._grpc_pool import _resolve_transport

    with HonuaClient(
        "https://honua.example.com", transport=httpx.MockTransport(lambda r: httpx.Response(200))
    ) as client:
        assert isinstance(client.grpc(target="honua.example.com:50051")._channel, grpc.Channel)
    assert _resolve_transport(None, "grpc-web") == "grpc-web"
    assert _resolve_transport("grpc", "grpc-web") == "grpc"
    with pytest.raises(ValueError, match="Unsupported gRPC transport"):
        _resolve_transport("http3", "grpc")
