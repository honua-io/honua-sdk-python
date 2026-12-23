"""A gRPC call carries the credential to the origin that the client is configured with, and to no other."""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError, async_connect, connect
from honua_sdk.grpc._web import grpc_web_base_url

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
@pytest.mark.parametrize("transport", ["grpc", "grpc-web"])
def test_a_spelling_of_the_configured_address_is_the_same_origin(target: str, transport: Any) -> None:
    with HonuaClient("https://api.example.test", api_key=API_KEY) as client:
        client.grpc(target=target, transport=transport).close()


def test_an_ipv6_address_has_one_origin_in_every_spelling() -> None:
    with HonuaClient("https://[::1]:8443", api_key=API_KEY) as client:
        client.grpc(target="[0:0:0:0:0:0:0:1]:8443").close()


@pytest.mark.parametrize(
    "target", ["api.example.test:80", "ipv4:203.0.113.5:443", "dns://192.0.2.53/api.example.test:443"]
)
def test_any_other_address_is_refused(target: str) -> None:
    with HonuaClient("https://api.example.test", api_key=API_KEY) as client:
        with pytest.raises(HonuaError, match="configured"):
            client.grpc(target=target)


@pytest.mark.parametrize(
    "target",
    [
        "api.example.test:443:9",
        "https://api.example.test",
        "unix:/api.example.test",
        "user@api.example.test:443",
        "api.example.test:443/path",
        "api.example.test:443?query",
        "api.example.test:443#part",
        "api.example.test:0",
        "api.example.test:\uff14\uff14\uff13",
        "api.example.test:99999",
        "api.example.test,other.example.test",
        "unix:1234",
        "ipv4:[::1]:443",
        "ipv6:127.0.0.1:443",
        "   ",
    ],
)
def test_a_target_that_is_not_an_address_is_refused(target: str) -> None:
    with HonuaClient("https://api.example.test", api_key=API_KEY) as client:
        with pytest.raises(ValueError, match="not a host with an optional port"):
            client.grpc(target=target)
    with pytest.raises(ValueError, match="not a host with an optional port"):
        HonuaClient("https://api.example.test", api_key=API_KEY, grpc_target=target)


def test_a_configured_target_that_is_not_text_is_refused() -> None:
    options: Any = {"grpc_target": 8081}

    with pytest.raises(TypeError, match="grpc_target must be a string"):
        HonuaClient("https://api.example.test", api_key=API_KEY, **options)


@pytest.mark.parametrize(
    ("target", "address"),
    [
        ("127.0.0.1", ("127.0.0.1", 443)),
        ("[::1]", ("::1", 443)),
        ("ipv6:[::1]:8443", ("::1", 8443)),
        ("ipv4:127.0.0.1:8443", ("127.0.0.1", 8443)),
        ("dns:///api.example.test", ("api.example.test", 443)),
        (" api.example.test:8443 ", ("api.example.test", 8443)),
    ],
)
def test_a_browser_transport_opens_the_address_that_a_grpc_channel_does(target: str, address: tuple[str, int]) -> None:
    url = httpx.URL(grpc_web_base_url(target, "http"))

    assert (url.host, url.port) == address


@pytest.mark.parametrize("target", ["ipv4:127.0.0.1:443,127.0.0.2:443", "dns://127.0.0.1/api.example.test"])
def test_a_browser_transport_refuses_a_target_that_is_not_one_address(target: str) -> None:
    with pytest.raises(ValueError, match="Name one host"):
        grpc_web_base_url(target, "https")


def test_a_configured_grpc_address_leaves_the_protocol_of_a_layer_alone() -> None:
    with HonuaClient("https://api.example.test", api_key=API_KEY, grpc_target="api.example.test:8081") as client:
        assert client.layer("parcels", 0).descriptor.protocol == "geoservices-feature-service"


def test_an_ipv6_base_url_is_its_own_grpc_address() -> None:
    with HonuaClient("https://[::1]:8443", api_key=API_KEY) as client:
        client.grpc(transport="grpc").close()
        client.grpc(target="ipv6:[::1]:8443").close()
