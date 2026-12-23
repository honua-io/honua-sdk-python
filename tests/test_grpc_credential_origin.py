"""A gRPC call carries the credential to the origin that the client is configured with, and to no other."""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError, async_connect, connect

grpc = pytest.importorskip("grpc")

from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as messages
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2_grpc as services

pytestmark = pytest.mark.anyio

API_KEY = "configured-key"
CLIENT_TYPES = [HonuaClient, AsyncHonuaClient]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _Origin(services.FeatureServiceServicer):
    """An empty layer that keeps the credential of every call that arrives."""

    def __init__(self) -> None:
        self.credentials: list[str | None] = []
        self._server = grpc.server(ThreadPoolExecutor(max_workers=2))
        services.add_FeatureServiceServicer_to_server(self, self._server)
        self.address = f"127.0.0.1:{self._server.add_insecure_port('127.0.0.1:0')}"
        self._server.start()

    def QueryFeatures(self, request: Any, context: Any) -> messages.QueryFeaturesResponse:
        self.credentials.append(dict(context.invocation_metadata()).get("x-api-key"))
        return messages.QueryFeaturesResponse()

    def stop(self) -> None:
        self._server.stop(0).wait()


@pytest.fixture
def origins() -> Iterator[tuple[_Origin, _Origin]]:
    configured, other = _Origin(), _Origin()
    yield configured, other
    configured.stop()
    other.stop()


async def _finish(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
async def test_a_layer_at_another_port_of_the_same_host_is_refused(
    client_type: type[Any], origins: tuple[_Origin, _Origin]
) -> None:
    configured, other = origins
    client = client_type(f"http://{configured.address}", api_key=API_KEY)
    await _finish(client.layer("parcels", 0, protocol="grpc").query())
    with pytest.raises(HonuaError, match="configured"):
        await _finish(client.layer("parcels", 0, protocol="grpc", grpc_target=other.address).query())
    await _finish(client.close())
    assert (configured.credentials, other.credentials) == ([API_KEY], [])


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
async def test_the_configured_grpc_address_gets_the_credential(
    client_type: type[Any], origins: tuple[_Origin, _Origin]
) -> None:
    configured, other = origins
    client = client_type("http://127.0.0.1:1", api_key=API_KEY, grpc_target=configured.address)
    await _finish(client.layer("parcels", 0, protocol="grpc").query())
    await _finish(client.with_options(timeout=5.0).layer("parcels", 0, protocol="grpc").query())
    elsewhere = client.with_options(base_url=f"http://{other.address}")
    with pytest.raises(HonuaError, match="configured"):
        elsewhere.grpc(target=configured.address)
    await _finish(elsewhere.close())
    await _finish(client.close())
    assert (configured.credentials, other.credentials) == ([API_KEY, API_KEY], [])


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
async def test_an_anonymous_client_may_open_another_address(
    client_type: type[Any], origins: tuple[_Origin, _Origin]
) -> None:
    configured, other = origins
    client = client_type(f"http://{configured.address}")
    await _finish(client.layer("parcels", 0, protocol="grpc", grpc_target=other.address).query())
    await _finish(client.close())
    assert other.credentials == [None]


async def test_an_address_from_a_discovery_reply_gets_no_credential(origins: tuple[_Origin, _Origin]) -> None:
    configured, other = origins
    base_url = f"http://{configured.address}"
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"grpcTarget": other.address}))
    with connect(base_url, api_key=API_KEY, transport=transport) as client:
        with pytest.raises(HonuaError, match="configured"):
            client.layer("parcels", 0, protocol="grpc").query()
    async with async_connect(base_url, api_key=API_KEY, transport=transport) as async_client:
        with pytest.raises(HonuaError, match="configured"):
            await async_client.layer("parcels", 0, protocol="grpc").query()
    with connect(base_url, api_key=API_KEY, transport=transport, grpc_target=configured.address) as client:
        client.layer("parcels", 0, protocol="grpc").query()
    assert (configured.credentials, other.credentials) == ([API_KEY], [])


@pytest.mark.parametrize("target", ["api.example.test", "dns:///API.example.test:443", "api.example.test.:443"])
def test_a_spelling_of_the_configured_address_is_the_same_origin(target: str) -> None:
    with HonuaClient("https://api.example.test", api_key=API_KEY) as client:
        client.grpc(target=target).close()


@pytest.mark.parametrize("target", ["api.example.test:80", "ipv4:203.0.113.5:443", "api.example.test:443:9"])
def test_any_other_address_is_refused(target: str) -> None:
    with HonuaClient("https://api.example.test", api_key=API_KEY) as client:
        with pytest.raises((HonuaError, ValueError)):
            client.grpc(target=target)
