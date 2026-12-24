"""Clients that build their own transport use the proxy that the environment names."""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaTransportError
from honua_sdk.async_geocoding import AsyncHonuaGeocodingClient
from honua_sdk._portal_models import PortalClientConfig
from honua_sdk.async_portal import AsyncHonuaPortalClient
from honua_sdk.geocoding import HonuaGeocodingClient
from honua_sdk.portal import HonuaPortalClient
from honua_sdk.protocols._scene_transport import _unwrap_async_transport, _unwrap_sync_transport

pytestmark = pytest.mark.anyio

_SERVER = "http://gis.example.test"
_KEY = "key-of-the-configured-server"
_VERSION = {"data": {"version": "2026.1.0", "metadataApiVersion": "v1", "serverTime": "2026-12-22T00:00:00Z"}}
_PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")


class _Proxy(BaseHTTPRequestHandler):
    """Records what it is asked to forward and answers in place of the target."""

    seen: list[tuple[str, dict[str, str]]]
    redirect_to: str | None

    def do_GET(self) -> None:
        cls = type(self)
        cls.seen.append((f"GET {self.path}", {name.lower(): value for name, value in self.headers.items()}))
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

    def do_CONNECT(self) -> None:
        type(self).seen.append((f"CONNECT {self.path}", {name.lower(): value for name, value in self.headers.items()}))
        self.send_error(403)

    def log_message(self, *_: Any) -> None:
        return


@pytest.fixture
def http_server() -> Iterator[tuple[type[_Proxy], str]]:
    handler = type("Handler", (_Proxy,), {"seen": [], "redirect_to": None})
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
    import httpx

    client = client_type(_SERVER, **_options())
    if client_type is HonuaClient:
        with httpx.Client(transport=_unwrap_sync_transport(client)) as assets:
            assets.get("http://tiles.example.test/tileset.json")
    else:
        async with httpx.AsyncClient(transport=_unwrap_async_transport(client)) as assets:
            await assets.get("http://tiles.example.test/tileset.json")
    await _close(client)

    ((request_line, headers),) = proxy.seen
    assert request_line == "GET http://tiles.example.test/tileset.json"
    assert "x-api-key" not in headers
