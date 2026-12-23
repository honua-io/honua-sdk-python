"""A gRPC call carries the credential to the origin that the client is configured with, and to no other."""

from __future__ import annotations

import inspect
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    HonuaClient,
    HonuaError,
    async_connect,
    connect,
)
from honua_sdk.connect import async_connect_source, connect_source
from honua_sdk._grpc_pool import grpc_target_from_base_url
from honua_sdk.grpc._web import grpc_web_base_url

grpc = pytest.importorskip("grpc")

from honua_sdk.grpc import QueryFeaturesRequest
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as messages
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2_grpc as services

pytestmark = pytest.mark.anyio

API_KEY = "configured-key"
CLIENT_TYPES = [HonuaClient, AsyncHonuaClient]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _Origin(services.FeatureServiceServicer):
    """An empty layer that keeps the metadata of every call that arrives."""

    def __init__(self, socket_name: str | None = None) -> None:
        self.metadata: list[dict[str, str | bytes]] = []
        self._server = grpc.server(ThreadPoolExecutor(max_workers=2))
        services.add_FeatureServiceServicer_to_server(self, self._server)
        self.address = f"127.0.0.1:{self._server.add_insecure_port('127.0.0.1:0')}"
        if socket_name is not None and sys.platform != "win32":
            self._server.add_insecure_port(f"unix:{socket_name}")
        self._server.start()

    def QueryFeatures(self, request: Any, context: Any) -> messages.QueryFeaturesResponse:
        self.metadata.append(dict(context.invocation_metadata()))
        return messages.QueryFeaturesResponse()

    @property
    def credentials(self) -> list[str | bytes | None]:
        return [call.get("x-api-key") for call in self.metadata]

    def stop(self) -> None:
        self._server.stop(0).wait()


@pytest.fixture
def origins() -> Iterator[tuple[_Origin, _Origin]]:
    configured, other = _Origin(), _Origin()
    yield configured, other
    configured.stop()
    other.stop()


@pytest.fixture
def in_temporary_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the path of a Unix socket within the length that every platform accepts."""
    monkeypatch.chdir(tmp_path)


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


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
@pytest.mark.parametrize(
    "name",
    ["authorization", "X-API-Key", "cookie", "proxy-authorization", "x-access-token", "x-service-key", "x-session"],
)
async def test_metadata_of_the_caller_goes_only_to_the_configured_address(
    client_type: type[Any], name: str, origins: tuple[_Origin, _Origin]
) -> None:
    configured, other = origins
    client = client_type(f"http://{configured.address}")
    metadata = {name: "caller-value"}
    await _finish(client.grpc(extra_metadata=metadata).query_features(QueryFeaturesRequest("parcels", 0)))
    for options in ({}, {"transport": "grpc-web"}):
        with pytest.raises(HonuaError, match="configured"):
            client.grpc(target=other.address, extra_metadata=metadata, **options)
    named = client_type("http://127.0.0.1:1", grpc_target=other.address)
    await _finish(named.grpc(extra_metadata=metadata).query_features(QueryFeaturesRequest("parcels", 0)))
    await _finish(named.close())
    await _finish(client.close())
    assert [call[name.lower()] for call in configured.metadata] == ["caller-value"]
    assert [call[name.lower()] for call in other.metadata] == ["caller-value"]


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
@pytest.mark.parametrize(
    "metadata",
    [
        {"cookie": "session=1"},
        {"x-access-token": "caller-value"},
        {"x-forwarded": "Bearer caller-value-1"},
        {"x-forwarded-bin": b"Bearer caller-value-1"},
    ],
)
async def test_a_credential_in_the_metadata_of_the_caller_needs_an_encrypted_channel(
    client_type: type[Any], metadata: dict[str, Any]
) -> None:
    client = client_type("http://maps.example.test")
    with pytest.raises(ValueError, match="plaintext"):
        client.grpc(extra_metadata=metadata)
    client.grpc(extra_metadata={"x-tenant": "alpha"})
    opted_in = client_type("http://maps.example.test", allow_insecure_http=True)
    opted_in.grpc(extra_metadata=metadata)
    await _finish(opted_in.close())
    await _finish(client.close())


def test_ordinary_metadata_does_not_limit_the_form_of_the_configured_target() -> None:
    with HonuaClient("http://127.0.0.1:1", grpc_target="unix:server.sock") as client:
        client.grpc(extra_metadata={"x-tenant": "alpha"})


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
@pytest.mark.parametrize(
    "scheme",
    [pytest.param("unix", marks=pytest.mark.skipif(sys.platform == "win32", reason="needs Unix sockets")), "dns"],
)
async def test_an_anonymous_client_opens_every_form_of_grpc_target(
    client_type: type[Any], scheme: str, in_temporary_directory: None
) -> None:
    origin = _Origin(socket_name="origin.sock")
    target = "unix:origin.sock" if scheme == "unix" else f"dns:{origin.address}"
    client = client_type("http://127.0.0.1:1", grpc_target=target)
    await _finish(client.grpc().query_features(QueryFeaturesRequest(service_id="parcels", layer_id=0)))
    await _finish(client.close())
    origin.stop()

    assert origin.credentials == [None]


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
@pytest.mark.parametrize("target", ["", "   "])
async def test_a_blank_target_means_the_origin_of_the_base_url(
    client_type: type[Any], target: str, origins: tuple[_Origin, _Origin]
) -> None:
    configured, _ = origins
    client = client_type(f"http://{configured.address}", api_key=API_KEY, grpc_target=target)
    await _finish(client.layer("parcels", 0, protocol="grpc").query())
    await _finish(client.close())

    assert configured.credentials == [API_KEY]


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
        "...",
        ".:443",
        "ipv4:[::1]:443",
        "ipv6:127.0.0.1:443",
        "   ",
    ],
)
def test_a_target_that_is_not_an_address_is_refused(target: str) -> None:
    with HonuaClient("https://api.example.test", api_key=API_KEY) as client:
        with pytest.raises(ValueError, match="not a host with an optional port"):
            client.grpc(target=target)
    if not target.isspace():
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
        ("dns:api.example.test:8443", ("api.example.test", 8443)),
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


@pytest.mark.parametrize("api_key", [API_KEY, None])
@pytest.mark.parametrize(
    ("base_url", "target"),
    [
        ("https://b\u00fccher.example", "xn--bcher-kva.example:443"),
        ("https://xn--bcher-kva.example", "xn--bcher-kva.example:443"),
        ("http://xds:8080", "dns:///xds:8080"),
        ("http://google-c2p:8080", "dns:///google-c2p:8080"),
        ("https://[fe80::1%25eth0]:8443", "[fe80::1%25eth0]:8443"),
    ],
)
def test_the_origin_of_every_base_url_is_a_grpc_address(base_url: str, target: str, api_key: str | None) -> None:
    with HonuaClient(base_url, api_key=api_key, allow_insecure_http=True) as client:
        client.grpc(transport="grpc-web")
        client.grpc(transport="grpc")

    assert grpc_target_from_base_url(httpx.URL(base_url)) == target


@pytest.mark.parametrize("client_type", CLIENT_TYPES)
async def test_spaces_around_a_target_are_not_part_of_the_address(
    client_type: type[Any], origins: tuple[_Origin, _Origin]
) -> None:
    configured, _ = origins
    client = client_type("http://127.0.0.1:1", api_key=API_KEY, grpc_target=f" {configured.address} ")
    layer = client.layer("parcels", 0, protocol="grpc", grpc_target=configured.address)
    await _finish(layer.query())
    channel = client.grpc(target=f" {configured.address} ")
    await _finish(channel.query_features(QueryFeaturesRequest(service_id="parcels", layer_id=0)))
    await _finish(client.close())

    assert configured.credentials == [API_KEY, API_KEY]


@pytest.mark.parametrize(
    "url", ["https://api.example.test/tiles.pmtiles", "https://api.example.test/rest/services/parcels/FeatureServer/0"]
)
async def test_a_connected_source_opens_its_layers_at_the_configured_grpc_address(url: str) -> None:
    with connect_source(url, grpc_target="api.example.test:8081") as source:
        assert source.client.default_grpc_target == "api.example.test:8081"
    async with await async_connect_source(url, grpc_target="api.example.test:8081") as source:
        assert source.client.default_grpc_target == "api.example.test:8081"


async def test_a_source_found_by_its_landing_page_keeps_the_configured_grpc_address() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"stac_version": "1.0.0", "id": "catalog"}))
    options: Any = {"transport": transport, "grpc_target": "api.example.test:8081"}
    with connect_source("https://api.example.test/catalog", **options) as source:
        assert source.client.default_grpc_target == "api.example.test:8081"
    async with await async_connect_source("https://api.example.test/catalog", **options) as source:
        assert source.client.default_grpc_target == "api.example.test:8081"
