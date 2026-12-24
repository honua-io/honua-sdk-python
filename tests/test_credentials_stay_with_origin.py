"""Realtime and MCP clients send their credentials to the configured origin only."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError, HonuaHttpError
from honua_sdk.agent_tools.mcp_client import (
    MCP_SESSION_HEADER,
    AsyncHonuaMcpClient,
    HonuaMcpClient,
    HonuaMcpError,
    McpClientConfig,
)
from honua_sdk.realtime import AsyncFeatureStreamClient, FeatureStreamConfig, WebSocketHandshakeError
from honua_sdk.realtime._transport import WebSocketConnectRequest, default_websocket_connect

pytestmark = pytest.mark.anyio

_SERVER = "https://gis.example.test"
_ENDPOINT = f"{_SERVER}/mcp"
_ELSEWHERE = "https://elsewhere.example.test/mcp"
_REDIRECTS = (301, 302, 303, 307, 308)


@asynccontextmanager
async def _server(reply: bytes) -> AsyncIterator[tuple[int, list[bytes]]]:
    """Answer every connection with *reply* and record what was asked."""
    requests: list[bytes] = []

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        requests.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(reply)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1], requests
    finally:
        server.close()


@asynccontextmanager
async def _redirecting_pair(status: int) -> AsyncIterator[tuple[int, list[bytes], list[bytes]]]:
    refusal = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n"
    async with _server(refusal) as (other_port, asked_elsewhere):
        redirect = (
            f"HTTP/1.1 {status} Moved\r\nLocation: ws://localhost:{other_port}/features\r\nContent-Length: 0\r\n\r\n"
        )
        async with _server(redirect.encode()) as (port, asked):
            yield port, asked, asked_elsewhere


@pytest.mark.parametrize("status", _REDIRECTS)
async def test_a_redirected_handshake_is_an_error_and_nothing_goes_elsewhere(status: int) -> None:
    pytest.importorskip("websockets")
    headers = {"X-API-Key": "key", "Authorization": "Bearer token"}
    async with _redirecting_pair(status) as (port, asked, asked_elsewhere):
        with pytest.raises(WebSocketHandshakeError) as refused:
            await default_websocket_connect(WebSocketConnectRequest(f"ws://127.0.0.1:{port}/features", headers))

    assert not refused.value.retryable
    assert len(asked) == 1
    assert asked_elsewhere == []


def _redirecting_http_client(asked: list[str]) -> httpx.AsyncClient:
    def redirect(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        return httpx.Response(302, headers={"Location": _ELSEWHERE})

    return httpx.AsyncClient(
        base_url=_SERVER, headers={"X-API-Key": "key"}, transport=httpx.MockTransport(redirect), follow_redirects=True
    )


@pytest.mark.parametrize("read", ["stream", "capabilities"])
async def test_a_feature_stream_does_not_follow_redirects_of_a_supplied_http_client(read: str) -> None:
    asked: list[str] = []
    async with _redirecting_http_client(asked) as http_client:
        config = FeatureStreamConfig(base_url=_SERVER, api_key="key", http_client=http_client, transport="sse")
        stream = AsyncFeatureStreamClient(config)
        with pytest.raises((WebSocketHandshakeError, HonuaHttpError)) as refused:
            await (stream.connect() if read == "stream" else stream.get_capabilities())

    assert refused.value.status_code == 302
    assert asked == ["gis.example.test"]


@pytest.mark.parametrize("status", [302, 307])
async def test_the_stream_of_a_client_stays_with_the_server_of_the_client(status: int) -> None:
    pytest.importorskip("websockets")
    async with _redirecting_pair(status) as (port, asked, asked_elsewhere):
        async with AsyncHonuaClient(f"http://127.0.0.1:{port}", api_key="key") as client:
            with pytest.raises(WebSocketHandshakeError):
                await client.feature_stream().connect()

    assert len(asked) == 1
    assert asked_elsewhere == []


async def _finish(answer: Any) -> Any:
    return await answer if hasattr(answer, "__await__") else answer


def _accept(request: httpx.Request) -> httpx.Response:
    if b'"initialize"' not in request.content:
        return httpx.Response(202)
    result = {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": {"name": "a", "version": "1"}}
    return httpx.Response(
        200, headers={MCP_SESSION_HEADER: "session"}, json={"jsonrpc": "2.0", "id": 1, "result": result}
    )


@pytest.mark.parametrize(
    ("operation", "accepted"),
    [("initialize", 0), ("initialize", 1), ("list_tools", 2), ("terminate_session", 2)],
    ids=["initialize", "initialized notification", "list tools", "end session"],
)
@pytest.mark.parametrize(
    "client_types",
    [(HonuaMcpClient, httpx.Client), (AsyncHonuaMcpClient, httpx.AsyncClient)],
    ids=["sync", "async"],
)
async def test_an_mcp_client_does_not_follow_redirects_of_a_supplied_http_client(
    client_types: tuple[Any, Any], operation: str, accepted: int
) -> None:
    client_type, http_type = client_types
    asked: list[str] = []

    def accept_then_redirect(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if len(asked) <= accepted:
            return _accept(request)
        return httpx.Response(307, headers={"Location": _ELSEWHERE})

    http_client = http_type(transport=httpx.MockTransport(accept_then_redirect), follow_redirects=True)
    client = client_type(McpClientConfig(_ENDPOINT, api_key="key"), http_client=http_client)
    if operation != "initialize":
        await _finish(client.initialize())

    with pytest.raises(HonuaMcpError):
        await _finish(getattr(client, operation)())

    assert asked == [_ENDPOINT] * (accepted + 1)


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient, HonuaAdminClient, AsyncHonuaAdminClient])
@pytest.mark.parametrize("status", _REDIRECTS)
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_no_redirect_takes_a_change_to_another_origin(client_type: Any, status: int, method: str) -> None:
    hosts: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(status, headers={"Location": f"{_ELSEWHERE}?password=long-password"})

    client = client_type(_SERVER, transport=httpx.MockTransport(answer), follow_redirects=True)

    with pytest.raises(HonuaError, match=f"redirect of a {method} request"):
        outcome = client._request(method, "/items", data={"password": "long-password"})
        await outcome if inspect.isawaitable(outcome) else outcome

    assert set(hosts) == {"gis.example.test"}


@pytest.mark.parametrize("status", _REDIRECTS)
async def test_a_password_goes_to_no_other_origin_and_its_answer_is_not_a_token(status: int) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "gis.example.test":
            return httpx.Response(status, headers={"Location": _ELSEWHERE})
        return httpx.Response(200, json={"token": "from elsewhere", "expires": 1})

    client = AsyncHonuaClient(_SERVER, transport=httpx.MockTransport(answer), follow_redirects=True)

    with pytest.raises(HonuaError, match="redirect of a POST request"):
        await client.portal().generate_token("user", "password")
