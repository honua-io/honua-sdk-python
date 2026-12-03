"""Unit tests for HonuaMcpClient and AsyncHonuaMcpClient (HTTP + SSE JSON-RPC 2.0)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from honua_sdk.agent_tools.mcp_client import (
    DEFAULT_MCP_PROTOCOL_VERSION,
    MCP_PROTOCOL_VERSION_HEADER,
    MCP_SESSION_HEADER,
    AsyncHonuaMcpClient,
    HonuaMcpClient,
    HonuaMcpError,
    McpClientConfig,
    extract_sse_jsonrpc_payload,
)


def _make_mcp_handler(recorded: list[dict[str, Any]], *, use_sse_for_call: bool = True) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": body,
            }
        )
        if request.method == "DELETE":
            return httpx.Response(204)

        assert isinstance(body, dict)
        rpc_method = body.get("method")
        rpc_id = body.get("id")

        if rpc_method == "initialize":
            return httpx.Response(
                200,
                headers={MCP_SESSION_HEADER: "mcp-sess-42"},
                json={
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "honua-mcp", "version": "1.0.0"},
                        "instructions": "Use spatial tools safely.",
                    },
                },
            )
        if rpc_method == "notifications/initialized":
            return httpx.Response(202)
        if rpc_method == "tools/list":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "tools": [
                            {
                                "name": "honua_query_features",
                                "description": "Query features",
                                "inputSchema": {"type": "object"},
                            }
                        ],
                        "nextCursor": "cur-2",
                    },
                },
            )
        if rpc_method == "tools/call":
            if body.get("params", {}).get("name") == "fail_rpc":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {"code": -32602, "message": "Invalid tool params", "data": {"field": "where"}},
                    },
                )
            if use_sse_for_call:
                sse = (
                    ": progress comment\n\n"
                    'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress","params":{"progress":50}}\n\n'
                    f'event: message\ndata: {{"jsonrpc":"2.0","id":{rpc_id},"result":{{"content":[{{"type":"text","text":"3 features"}}],"isError":false,"structuredContent":{{"count":3}}}}}}\n\n'
                )
                return httpx.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    content=sse.encode("utf-8"),
                )
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {"content": [{"type": "text", "text": "ok"}], "isError": False},
                },
            )
        if rpc_method == "resources/list":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "resources": [
                            {
                                "uri": "honua://services/parcels",
                                "name": "Parcels",
                                "mimeType": "application/json",
                            }
                        ]
                    },
                },
            )
        if rpc_method == "resources/read":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "contents": [
                            {
                                "uri": "honua://services/parcels",
                                "mimeType": "application/json",
                                "text": '{"layers":[0]}',
                            }
                        ]
                    },
                },
            )
        return httpx.Response(500, json={"error": {"code": -32603, "message": "Internal error"}})

    return handler


def test_sync_mcp_client_full_lifecycle_with_sse_and_errors() -> None:
    recorded: list[dict[str, Any]] = []
    config = McpClientConfig(
        endpoint_url="https://demo.honua.io/mcp",
        api_key="secret-mcp-key",
    )
    with HonuaMcpClient(config, transport=httpx.MockTransport(_make_mcp_handler(recorded))) as client:
        init = client.initialize()
        assert init.protocol_version == DEFAULT_MCP_PROTOCOL_VERSION
        assert init.session_id == "mcp-sess-42"
        assert init.server_info is not None and init.server_info.name == "honua-mcp"
        assert client.session_id == "mcp-sess-42"

        # Initialize omitted MCP-Protocol-Version, notifications/initialized included it + session header.
        assert MCP_PROTOCOL_VERSION_HEADER.lower() not in recorded[0]["headers"]
        assert recorded[0]["headers"]["accept"] == "application/json, text/event-stream"
        assert recorded[0]["headers"]["x-api-key"] == "secret-mcp-key"
        assert recorded[1]["headers"][MCP_SESSION_HEADER.lower()] == "mcp-sess-42"
        assert recorded[1]["headers"][MCP_PROTOCOL_VERSION_HEADER.lower()] == "2025-03-26"

        tools = client.list_tools(cursor="cur-1")
        assert len(tools.tools) == 1
        assert tools.tools[0].name == "honua_query_features"
        assert tools.next_cursor == "cur-2"

        call_res = client.call_tool("honua_query_features", {"where": "1=1"})
        assert call_res.is_error is False
        assert call_res.content[0].text == "3 features"
        assert call_res.structured_content == {"count": 3}

        resources = client.list_resources()
        assert resources.resources[0].uri == "honua://services/parcels"

        read = client.read_resource("honua://services/parcels")
        assert read.contents[0].text == '{"layers":[0]}'

        with pytest.raises(HonuaMcpError) as exc_info:
            client.call_tool("fail_rpc")
        assert exc_info.value.rpc_code == -32602
        assert exc_info.value.rpc_data == {"field": "where"}

        client.terminate_session()
        assert client.session_id is None
        assert recorded[-1]["method"] == "DELETE"
        assert recorded[-1]["headers"][MCP_SESSION_HEADER.lower()] == "mcp-sess-42"


@pytest.mark.anyio
async def test_async_mcp_client_lifecycle_and_size_bound() -> None:
    recorded: list[dict[str, Any]] = []
    config = McpClientConfig(endpoint_url="https://demo.honua.io/mcp")
    async with AsyncHonuaMcpClient(config, transport=httpx.MockTransport(_make_mcp_handler(recorded))) as client:
        init = await client.initialize()
        assert init.session_id == "mcp-sess-42"
        tools = await client.list_tools()
        assert tools.tools[0].name == "honua_query_features"
        res = await client.call_tool("honua_query_features")
        assert res.structured_content == {"count": 3}
        resources = await client.list_resources()
        assert len(resources.resources) == 1
        read = await client.read_resource("honua://services/parcels")
        assert len(read.contents) == 1
        await client.terminate_session()
        assert client.session_id is None

    # Bounded response guard
    def huge_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 256)

    small_cfg = McpClientConfig(endpoint_url="https://demo.honua.io/mcp", max_response_bytes=64)
    async with AsyncHonuaMcpClient(small_cfg, transport=httpx.MockTransport(huge_handler)) as client:
        with pytest.raises(HonuaMcpError, match="exceeded maximum allowed size"):
            await client.list_tools()


def test_mcp_config_validation_and_sse_parser() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        McpClientConfig(endpoint_url="   ")
    with pytest.raises(ValueError, match="http:// or https://"):
        McpClientConfig(endpoint_url="ftp://demo.honua.io/mcp")
    with pytest.raises(ValueError, match="credentials"):
        McpClientConfig(endpoint_url="https://user:pass@demo.honua.io/mcp")
    with pytest.raises(ValueError):
        McpClientConfig(endpoint_url="http://demo.honua.io/mcp", api_key="secret")

    sse = (
        'data: {"jsonrpc":"2.0","method":"notifications/log"}\n\n'
        'data: {"jsonrpc":"2.0","id":7,"result":{"ok":true}}\n\n'
    )
    assert extract_sse_jsonrpc_payload(sse, expected_id=7) == '{"jsonrpc":"2.0","id":7,"result":{"ok":true}}'
    assert extract_sse_jsonrpc_payload(sse, expected_id=None) == '{"jsonrpc":"2.0","id":7,"result":{"ok":true}}'
    assert extract_sse_jsonrpc_payload(sse, expected_id=99) is None
    assert extract_sse_jsonrpc_payload("data: not-json\n\ndata: [1,2,3]\n") is None


def test_mcp_error_paths_and_auth_providers() -> None:
    from honua_sdk.auth import StaticAuthProvider

    cfg = McpClientConfig(
        endpoint_url="https://demo.honua.io/mcp",
        auth_provider=StaticAuthProvider({"X-API-Key": "tok"}),
        max_response_bytes=128,
    )

    def http_rpc_err(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"jsonrpc": "2.0", "id": 1, "error": {"code": -32600, "message": "Bad RPC"}})

    with HonuaMcpClient(cfg, transport=httpx.MockTransport(http_rpc_err)) as client:
        with pytest.raises(HonuaMcpError, match="Bad RPC") as exc_info:
            client.list_tools()
        assert exc_info.value.status_code == 400
        assert exc_info.value.rpc_code == -32600
        assert exc_info.value.receipt is not None
        assert client.negotiated_protocol_version == DEFAULT_MCP_PROTOCOL_VERSION

    def plain_500(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="server error")

    with HonuaMcpClient(cfg, transport=httpx.MockTransport(plain_500)) as client:
        with pytest.raises(HonuaMcpError, match="status 500"):
            client.list_tools()

    def empty_sse(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=b": ping\n\n")

    with HonuaMcpClient(cfg, transport=httpx.MockTransport(empty_sse)) as client:
        with pytest.raises(HonuaMcpError, match="did not contain a JSON-RPC response"):
            client.list_tools()

    def bad_json(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{not-json")

    with HonuaMcpClient(cfg, transport=httpx.MockTransport(bad_json)) as client:
        with pytest.raises(HonuaMcpError, match="malformed JSON-RPC"):
            client.list_tools()

    def missing_result(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1})

    with HonuaMcpClient(cfg, transport=httpx.MockTransport(missing_result)) as client:
        with pytest.raises(HonuaMcpError, match="JSON object result"):
            client.list_tools()

    def declared_too_big(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Length": "9999"}, content=b"{}")

    with HonuaMcpClient(cfg, transport=httpx.MockTransport(declared_too_big)) as client:
        with pytest.raises(HonuaMcpError, match="exceeded maximum allowed size"):
            client.list_tools()

    def net_fail(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=req)

    with HonuaMcpClient(cfg, transport=httpx.MockTransport(net_fail)) as client:
        with pytest.raises(HonuaMcpError, match="MCP transport error"):
            client.list_tools()
        with pytest.raises(ValueError, match="Tool name"):
            client.call_tool("   ")
        with pytest.raises(ValueError, match="Resource uri"):
            client.read_resource("")
        # No-op terminate when no session exists
        client.terminate_session()


@pytest.mark.anyio
async def test_async_mcp_error_paths() -> None:
    from honua_sdk.auth import StaticAuthProvider

    cfg = McpClientConfig(
        endpoint_url="https://demo.honua.io/mcp",
        auth_provider=StaticAuthProvider({"X-API-Key": "tok"}),
        max_response_bytes=128,
    )

    def net_fail(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=req)

    async with AsyncHonuaMcpClient(cfg, transport=httpx.MockTransport(net_fail)) as client:
        assert client.negotiated_protocol_version == DEFAULT_MCP_PROTOCOL_VERSION
        with pytest.raises(HonuaMcpError, match="MCP transport error"):
            await client.list_tools()
        with pytest.raises(ValueError, match="Tool name"):
            await client.call_tool("")
        with pytest.raises(ValueError, match="Resource uri"):
            await client.read_resource(" ")
        await client.terminate_session()

    def declared_too_big(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Length": "9999"}, content=b"{}")

    async with AsyncHonuaMcpClient(cfg, transport=httpx.MockTransport(declared_too_big)) as client:
        with pytest.raises(HonuaMcpError, match="exceeded maximum allowed size"):
            await client.list_tools()

