"""Clients that build their own transport use the proxy that the environment names."""

from __future__ import annotations

import inspect
import json
import os
import socket
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import product
from threading import Thread
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError, HonuaTransportError
from honua_sdk._retry import RetryTransport
from honua_sdk.async_geocoding import AsyncHonuaGeocodingClient
from honua_sdk._async_retry import AsyncRetryTransport
from honua_sdk._oauth_common import OAuthEndpointRequest, post_oauth_form, post_oauth_form_async
from honua_sdk._portal_models import PortalClientConfig
from honua_sdk.async_portal import AsyncHonuaPortalClient
from honua_sdk.geocoding import HonuaGeocodingClient
from honua_sdk.grpc import QueryFeaturesRequest
from honua_sdk.grpc._proxy import proxy_channel_options
from honua_sdk.portal import HonuaPortalClient
from honua_sdk.protocols import SceneAccessFetchOptions
from honua_sdk.protocols._scene_transport import _fetch_public_endpoint_async, _fetch_public_endpoint_sync
from honua_sdk.realtime._transport import WebSocketConnectRequest, default_websocket_connect

pytestmark = pytest.mark.anyio

_SERVER = "http://gis.example.test"
_KEY = "key-of-the-configured-server"
_VERSION = {"data": {"version": "2026.1.0", "metadataApiVersion": "v1", "serverTime": "2026-12-22T00:00:00Z"}}
_PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")


class _Proxy(BaseHTTPRequestHandler):
    """Records what it is asked to forward and answers in place of the target."""

    seen: list[tuple[str, dict[str, str]]]
    bodies: list[bytes]
    redirect_to: str | None

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or "0")
        return self.rfile.read(length) if length > 0 else b""

    def do_GET(self) -> None:
        cls = type(self)
        cls.bodies.append(self._read_body())
        cls.seen.append((f"{self.command} {self.path}", {name.lower(): value for name, value in self.headers.items()}))
        if cls.redirect_to is not None and not self.path.startswith(cls.redirect_to):
            self.send_response(302)
            self.send_header("Location", cls.redirect_to + "/rest/services")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({"services": [], "results": [], "candidates": [], **_VERSION}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET

    def do_CONNECT(self) -> None:
        type(self).seen.append((f"CONNECT {self.path}", {name.lower(): value for name, value in self.headers.items()}))
        self.send_error(403)

    def log_message(self, *_: Any) -> None:
        return

_SECURE_SERVER = "https://gis.example.test"

@pytest.fixture
def http_server() -> Iterator[tuple[type[_Proxy], str]]:
    handler = type("Handler", (_Proxy,), {"seen": [], "bodies": [], "redirect_to": None})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    Thread(target=server.serve_forever, daemon=True).start()
    yield handler, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def proxy(http_server: tuple[type[_Proxy], str], monkeypatch: pytest.MonkeyPatch) -> type[_Proxy]:
    handler, address = http_server
    for name in _PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.setenv("HTTP_PROXY", address)
    monkeypatch.setenv("HTTPS_PROXY", address)
    return handler


def _closed_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


async def _close(client: Any) -> None:
    await _finish(client.close())


def _options(**extra: Any) -> dict[str, Any]:
    return {"api_key": _KEY, "max_retries": 0, "timeout": 5.0, "allow_insecure_http": True, **extra}


def _portal(portal_type: Any) -> Callable[[str], Any]:
    return lambda url: portal_type(url, config=PortalClientConfig(**_options()))


_CLIENTS: dict[str, tuple[Callable[[str], Any], Callable[[Any], Any]]] = {
    "data": (lambda url: HonuaClient(url, **_options()), lambda client: client.list_services()),
    "async data": (lambda url: AsyncHonuaClient(url, **_options()), lambda client: client.list_services()),
    "clone": (
        lambda url: HonuaClient("http://first.example.test", **_options()).with_options(base_url=url),
        lambda client: client.list_services(),
    ),
    "admin": (lambda url: HonuaAdminClient(url, **_options()), lambda client: client.get_version()),
    "async admin": (lambda url: AsyncHonuaAdminClient(url, **_options()), lambda client: client.get_version()),
    "portal": (_portal(HonuaPortalClient), lambda client: client.search("parcels")),
    "async portal": (_portal(AsyncHonuaPortalClient), lambda client: client.search("parcels")),
    "geocoding": (lambda url: HonuaGeocodingClient(url, **_options()), lambda client: client.forward_geocode("1 Main St")),
    "async geocoding": (
        lambda url: AsyncHonuaGeocodingClient(url, **_options()),
        lambda client: client.forward_geocode("1 Main St"),
    ),
}


@pytest.mark.parametrize("name", _CLIENTS)
async def test_requests_go_through_the_proxy_with_the_credential_of_the_server(name: str, proxy: type[_Proxy]) -> None:
    build, call = _CLIENTS[name]
    client = build(_SERVER)

    await _finish(call(client))
    await _close(client)

    ((request_line, headers),) = proxy.seen
    assert request_line.startswith(f"GET {_SERVER}/")
    assert headers["x-api-key"] == _KEY


@pytest.mark.parametrize("name", _CLIENTS)
async def test_https_requests_open_a_tunnel_that_does_not_show_the_credential(name: str, proxy: type[_Proxy]) -> None:
    build, call = _CLIENTS[name]
    client = build("https://gis.example.test")

    with pytest.raises(HonuaTransportError):
        await _finish(call(client))
    await _close(client)

    ((request_line, headers),) = proxy.seen
    assert request_line == "CONNECT gis.example.test:443"
    assert _KEY not in headers.values()


@pytest.mark.parametrize("name", _CLIENTS)
async def test_hosts_in_no_proxy_are_reached_directly(
    name: str, proxy: type[_Proxy], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NO_PROXY", "gis.example.test")
    build, call = _CLIENTS[name]
    client = build(_SERVER)

    with pytest.raises(HonuaTransportError):
        await _finish(call(client))
    await _close(client)

    assert proxy.seen == []


@pytest.mark.parametrize("name", _CLIENTS)
async def test_loopback_servers_are_reached_directly(
    name: str, http_server: tuple[type[_Proxy], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    handler, address = http_server
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example.test:3128")
    build, call = _CLIENTS[name]
    client = build(address)

    await _finish(call(client))
    await _close(client)

    ((request_line, headers),) = handler.seen
    assert request_line.startswith("GET /")
    assert headers["x-api-key"] == _KEY


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient, HonuaAdminClient, AsyncHonuaAdminClient])
async def test_a_redirect_to_another_origin_carries_no_credential_through_the_proxy(
    client_type: Any, proxy: type[_Proxy]
) -> None:
    proxy.redirect_to = "http://elsewhere.example.test"
    client = client_type(_SERVER, **_options(follow_redirects=True))

    await _finish(client.get_version() if hasattr(client, "get_version") else client.list_services())
    await _close(client)

    (first, first_headers), (second, second_headers) = proxy.seen
    assert first.startswith(f"GET {_SERVER}/")
    assert first_headers["x-api-key"] == _KEY
    assert second.startswith("GET http://elsewhere.example.test/")
    assert "x-api-key" not in second_headers
    assert "authorization" not in second_headers


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_scene_assets_are_fetched_through_the_proxy_without_the_credential(
    client_type: Any, proxy: type[_Proxy]
) -> None:
    client = client_type(_SERVER, **_options())
    fetch: Any = _fetch_public_endpoint_sync if client_type is HonuaClient else _fetch_public_endpoint_async
    config = {"error_cls": HonuaError, "fetch_options": SceneAccessFetchOptions()}

    await _finish(fetch(client, "http://tiles.example.test/tileset.json", config))
    await _close(client)

    ((request_line, headers),) = proxy.seen
    assert request_line == "GET http://tiles.example.test/tileset.json"
    assert "x-api-key" not in headers


async def _query_over_grpc(client: Any, transport: str) -> None:
    grpc_client = client.grpc(transport=transport, timeout=5.0)
    with pytest.raises(HonuaTransportError):
        await _finish(grpc_client.query_features(QueryFeaturesRequest(service_id="parcels", layer_id=0)))
    await _close(client)


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("transport", ["grpc", "grpc-web"])
async def test_grpc_opens_a_tunnel_through_the_proxy_that_does_not_show_the_credential(
    client_type: Any, transport: str, proxy: type[_Proxy]
) -> None:
    await _query_over_grpc(client_type("https://gis.example.test", **_options()), transport)

    assert {request_line for request_line, _ in proxy.seen} == {"CONNECT gis.example.test:443"}
    assert all(_KEY not in headers.values() for _, headers in proxy.seen)


@pytest.mark.parametrize("connection", list(product([HonuaClient, AsyncHonuaClient], ["grpc", "grpc-web"])))
async def test_grpc_to_a_loopback_server_never_reaches_the_proxy(
    connection: tuple[Any, str], proxy: type[_Proxy], monkeypatch: pytest.MonkeyPatch
) -> None:
    client_type, transport = connection
    monkeypatch.setenv("http_proxy", os.environ["HTTP_PROXY"])

    await _query_over_grpc(client_type(f"http://127.0.0.1:{_closed_port()}", **_options()), transport)

    assert proxy.seen == []


_WITHOUT_PROXY = {"grpc.enable_http_proxy": 0}


def _native_options(target: str, *, plaintext: bool = False) -> dict[str, Any]:
    return dict(proxy_channel_options(target, plaintext=plaintext))


def test_a_grpc_channel_uses_the_proxy_of_its_scheme(proxy: type[_Proxy], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "secure.example.test:3128")

    assert _native_options("gis.example.test:443") == {"grpc.http_proxy": "http://secure.example.test:3128"}
    assert _native_options("gis.example.test:80", plaintext=True) == {"grpc.http_proxy": os.environ["HTTP_PROXY"]}


@pytest.mark.parametrize("address", ["http://proxy.example.test", "http://user:word@proxy.example.test", "http://[::2]"])
def test_a_proxy_without_a_port_has_the_port_of_the_http_clients(
    address: str, proxy: type[_Proxy], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", address)

    assert _native_options("gis.example.test:443") == {"grpc.http_proxy": f"{address}:80"}


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_a_grpc_channel_never_uses_the_proxy_of_the_other_scheme(
    scheme: str, proxy: type[_Proxy], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY"):
        monkeypatch.delenv(name)
    monkeypatch.setenv(f"{scheme}_proxy", "http://proxy.example.test:3128")

    assert _native_options("gis.example.test:443", plaintext=scheme == "https") == _WITHOUT_PROXY


@pytest.mark.parametrize("exempt", ["gis.example.test", ".example.test", "https://gis.example.test", "*"])
def test_a_grpc_channel_follows_no_proxy(exempt: str, proxy: type[_Proxy], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_PROXY", exempt)

    assert _native_options("gis.example.test:443") == _WITHOUT_PROXY


def test_a_grpc_channel_to_a_loopback_name_has_no_proxy(proxy: type[_Proxy]) -> None:
    assert _native_options("dns:///localhost:443") == _WITHOUT_PROXY


def test_the_proxy_variable_of_grpc_stays_in_force(proxy: type[_Proxy], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("grpc_proxy", "http://other.example.test:3128")

    assert _native_options("gis.example.test:443") == {}


@pytest.mark.parametrize("post", [post_oauth_form, post_oauth_form_async])
async def test_a_loopback_token_endpoint_is_reached_directly(
    post: Any, http_server: tuple[type[_Proxy], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    handler, address = http_server
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example.test:3128")

    await _finish(post(OAuthEndpointRequest(f"{address}/token", {"grant_type": "client_credentials"})))

    assert [request_line for request_line, _ in handler.seen] == ["POST /token"]
    assert handler.bodies == [b"grant_type=client_credentials"]


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_an_unusable_proxy_variable_does_not_disturb_a_loopback_server(
    client_type: Any, http_server: tuple[type[_Proxy], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    handler, address = http_server
    monkeypatch.setenv("ALL_PROXY", "unknown://proxy.example.test:1")
    client = client_type(address, **_options())

    await _finish(client.list_services())
    await _close(client)

    assert len(handler.seen) == 1


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("variable", [("NO_PROXY", "[fd00::"), ("ALL_PROXY", "unknown://proxy.example.test:1")])
async def test_an_unusable_proxy_variable_is_reported_as_a_transport_error(
    client_type: Any, variable: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(*variable)
    client = client_type(_SECURE_SERVER)

    with pytest.raises(HonuaTransportError):
        await _finish(client.list_services())
    if variable[0] == "NO_PROXY":
        with pytest.raises(HonuaTransportError):
            await _query_over_grpc(client, "grpc")


async def test_a_web_socket_to_a_loopback_server_never_reaches_the_proxy(proxy: type[_Proxy]) -> None:
    pytest.importorskip("websockets")
    request = WebSocketConnectRequest(
        url=f"ws://localhost:{_closed_port()}/features", headers={"X-API-Key": _KEY}, max_message_bytes=1024
    )

    with pytest.raises(OSError):
        await default_websocket_connect(request)

    assert proxy.seen == []


@pytest.mark.parametrize(
    "build",
    [
        lambda chosen: HonuaClient(_SECURE_SERVER, transport=httpx.HTTPTransport(proxy=chosen)),
        lambda chosen: HonuaClient(_SECURE_SERVER, client=httpx.Client(base_url=_SECURE_SERVER, proxy=chosen)),
        lambda chosen: AsyncHonuaClient(_SECURE_SERVER, transport=httpx.AsyncHTTPTransport(proxy=chosen)),
        lambda chosen: AsyncHonuaClient(
            _SECURE_SERVER, client=httpx.AsyncClient(base_url=_SECURE_SERVER, proxy=chosen)
        ),
        lambda chosen: HonuaClient(
            _SECURE_SERVER,
            client=httpx.Client(transport=RetryTransport(httpx.HTTPTransport()), proxy=chosen, base_url=_SECURE_SERVER),
        ),
        lambda chosen: AsyncHonuaClient(
            _SECURE_SERVER,
            client=httpx.AsyncClient(
                transport=AsyncRetryTransport(httpx.AsyncHTTPTransport()), proxy=chosen, base_url=_SECURE_SERVER
            ),
        ),
    ],
)
async def test_grpc_web_uses_the_connections_that_the_caller_supplied(
    build: Callable[[str], Any], proxy: type[_Proxy], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = build(os.environ["HTTPS_PROXY"])
    monkeypatch.setenv("HTTPS_PROXY", "http://unused.example.test:3128")

    await _query_over_grpc(client, "grpc-web")

    assert {request_line for request_line, _ in proxy.seen} == {"CONNECT gis.example.test:443"}
