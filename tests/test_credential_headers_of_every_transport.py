"""Every transport recognises the same credential headers and refuses them over plain HTTP."""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.agent_tools.mcp_client import HonuaMcpClient, McpClientConfig
from honua_sdk.async_geocoding import AsyncHonuaGeocodingClient
from honua_sdk.cog import CogSession, CogSessionOptions
from honua_sdk.geocoding import HonuaGeocodingClient
from honua_sdk.protocols._scene_scope import sanitize_scene_headers
from honua_sdk.realtime import FeatureStreamConfig

pytest.importorskip("grpc")
pytestmark = pytest.mark.anyio

_PLAIN = "http://data.example.test"
_Send = Callable[[dict[str, str]], Any]


def _answer(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"services": [], "candidates": []})


def _supplied(headers: dict[str, str], kind: Any = httpx.Client) -> Any:
    return kind(transport=httpx.MockTransport(_answer), base_url=_PLAIN, headers=headers)


def _call(client_type: Any, read: Callable[..., Any]) -> _Send:
    return lambda headers: read(client_type(_PLAIN, transport=httpx.MockTransport(_answer)), extra_headers=headers)


def _grpc(client_type: Any, transport: str) -> _Send:
    return lambda headers: client_type(_PLAIN).grpc(extra_metadata=headers, transport=transport)


def _grpc_web_call(kind: str) -> _Send:
    async def send(headers: dict[str, str]) -> None:
        grpc_errors = importlib.import_module("grpc").RpcError
        web_client = httpx.AsyncClient if kind.startswith("Async") else httpx.Client
        channel = getattr(importlib.import_module("honua_sdk.grpc"), kind)(
            _PLAIN, http_client=_supplied({}, web_client)
        )
        call = channel.unary_unary("/honua.Test/Read", lambda _: b"", lambda reply: reply)
        with pytest.raises(grpc_errors):
            await _finish(call(None, metadata=[(name.lower(), value) for name, value in headers.items()]))

    return send


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


_TRANSPORTS: dict[str, _Send] = {
    "HTTP": _call(HonuaClient, HonuaClient.list_services),
    "async HTTP": _call(AsyncHonuaClient, AsyncHonuaClient.list_services),
    "admin": _call(HonuaAdminClient, lambda client, **options: client._request("GET", "/x", **options)),
    "async admin": _call(AsyncHonuaAdminClient, lambda client, **options: client._request("GET", "/x", **options)),
    "geocoding": _call(
        HonuaGeocodingClient, lambda client, **options: client.forward_geocode("1 Main St", **options)
    ),
    "async geocoding": _call(
        AsyncHonuaGeocodingClient, lambda client, **options: client.forward_geocode("1 Main St", **options)
    ),
    "supplied HTTP client": lambda headers: HonuaClient(_PLAIN, client=_supplied(headers)).list_services(),
    "gRPC": _grpc(HonuaClient, "grpc"),
    "async gRPC": _grpc(AsyncHonuaClient, "grpc"),
    "gRPC-web": _grpc(HonuaClient, "grpc-web"),
    "async gRPC-web": _grpc(AsyncHonuaClient, "grpc-web"),
    "gRPC-web call": _grpc_web_call("GrpcWebChannel"),
    "async gRPC-web call": _grpc_web_call("AsyncGrpcWebChannel"),
    "WebSocket": lambda headers: FeatureStreamConfig(_PLAIN, extra_headers=headers),
    "WebSocket with a supplied client": lambda headers: FeatureStreamConfig(
        _PLAIN, http_client=_supplied(headers, httpx.AsyncClient)
    ),
    "MCP": lambda headers: McpClientConfig(_PLAIN, extra_headers=headers),
    "MCP with a supplied client": lambda headers: HonuaMcpClient(
        McpClientConfig(_PLAIN), http_client=_supplied(headers)
    ),
    "raster": lambda headers: CogSession.open(f"{_PLAIN}/a.tif", options=CogSessionOptions(headers=headers)),
}
_CREDENTIALS = [
    ("Authorization", "Basic dXNlcjpwYXNz"),
    ("Proxy-Authorization", "Basic dXNlcjpwYXNz"),
    ("Cookie", "id=1"),
    ("X-API-Key", "secret"),
    ("Ocp-Apim-Subscription-Key", "secret"),
    ("X-Session-Id", "secret"),
    ("X-Honua-Token", "secret"),
    ("X-Upstream", "Bearer abcdefghijklmnop"),
]


@pytest.mark.parametrize("transport", _TRANSPORTS)
@pytest.mark.parametrize(("name", "value"), _CREDENTIALS, ids=[name for name, _ in _CREDENTIALS])
async def test_a_credential_header_is_refused_over_plain_http(transport: str, name: str, value: str) -> None:
    with pytest.raises(ValueError, match="(?i)plain HTTP|plaintext|Refusing to send credentials") as refused:
        await _finish(_TRANSPORTS[transport]({name: value}))

    assert value not in str(refused.value)


@pytest.mark.parametrize(("name", "value"), _CREDENTIALS, ids=[name for name, _ in _CREDENTIALS])
def test_a_credential_header_is_not_sent_to_the_host_of_a_scene_asset(name: str, value: str) -> None:
    assert sanitize_scene_headers({name: value, "X-Trace": "1"}) == {"X-Trace": "1"}


@pytest.mark.parametrize("transport", _TRANSPORTS)
@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("Idempotency-Key", "4be3fe2e1f434d479d197d4ef6c5c2f1"),
        ("traceparent", "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"),
        ("X-Trace", "1"),
    ],
    ids=["idempotency key", "trace context", "trace"],
)
async def test_an_ordinary_header_is_sent_over_plain_http(transport: str, name: str, value: str) -> None:
    await _finish(_TRANSPORTS[transport]({name: value}))
