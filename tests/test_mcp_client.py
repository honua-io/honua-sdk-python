"""Unit tests for HonuaMcpClient and AsyncHonuaMcpClient (HTTP + SSE JSON-RPC 2.0)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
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
from honua_sdk.auth import StaticAuthProvider


def _rpc_result(rpc_id: Any, result: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": rpc_id, "result": result})


def _dispatch_prompt_rpc(rpc_method: str, rpc_id: Any, body: dict[str, Any]) -> httpx.Response | None:
    if rpc_method == "prompts/list":
        return _rpc_result(
            rpc_id,
            {
                "prompts": [
                    {
                        "name": "spatial_summary",
                        "description": "Summarize spatial query results",
                        "arguments": [{"name": "layer", "description": "Layer id", "required": True}],
                    }
                ],
                "nextCursor": "p-cur-2",
            },
        )
    if rpc_method == "prompts/get":
        args = body.get("params", {}).get("arguments") or {}
        layer = args.get("layer", "default")
        return _rpc_result(
            rpc_id,
            {
                "description": "Summarize spatial query results",
                "messages": [{"role": "user", "content": {"type": "text", "text": f"Summarize layer {layer}."}}],
            },
        )
    return None


def _dispatch_mcp_rpc(body: dict[str, Any]) -> httpx.Response:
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
        return _rpc_result(
            rpc_id,
            {"tools": [{"name": "honua_query_features", "inputSchema": {"type": "object"}}], "nextCursor": "cur-2"},
        )
    if rpc_method == "tools/call":
        if body.get("params", {}).get("name") == "fail_rpc":
            return httpx.Response(
                200,
                json={"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32602, "message": "Invalid tool params", "data": {"field": "where"}}},
            )
        sse = (
            ": progress comment\n\n"
            'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress","params":{"progress":50}}\n\n'
            f'event: message\ndata: {{"jsonrpc":"2.0","id":{rpc_id},"result":{{"content":[{{"type":"text","text":"3 features"}}],"isError":false,"structuredContent":{{"count":3}}}}}}\n\n'
        )
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=sse.encode("utf-8"))
    if rpc_method == "resources/list":
        return _rpc_result(rpc_id, {"resources": [{"uri": "honua://services/parcels", "name": "Parcels"}]})
    if rpc_method == "resources/read":
        return _rpc_result(rpc_id, {"contents": [{"uri": "honua://services/parcels", "text": '{"layers":[0]}'}]})
    prompt_resp = _dispatch_prompt_rpc(str(rpc_method), rpc_id, body)
    if prompt_resp is not None:
        return prompt_resp
    return httpx.Response(500, json={"error": {"code": -32603, "message": "Internal error"}})


def _make_mcp_handler(recorded: list[dict[str, Any]]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append({"method": request.method, "headers": dict(request.headers), "body": body})
        if request.method == "DELETE":
            return httpx.Response(204)
        assert isinstance(body, dict)
        return _dispatch_mcp_rpc(body)

    return handler


def test_sync_mcp_client_full_lifecycle() -> None:
    recorded: list[dict[str, Any]] = []
    config = McpClientConfig(endpoint_url="https://demo.honua.io/mcp", api_key="secret-mcp-key")
    with HonuaMcpClient(config, transport=httpx.MockTransport(_make_mcp_handler(recorded))) as client:
        init = client.initialize()
        assert init.protocol_version == DEFAULT_MCP_PROTOCOL_VERSION
        assert init.session_id == "mcp-sess-42"
        assert MCP_PROTOCOL_VERSION_HEADER.lower() not in recorded[0]["headers"]
        assert recorded[1]["headers"][MCP_SESSION_HEADER.lower()] == "mcp-sess-42"

        assert client.list_tools(cursor="cur-1").next_cursor == "cur-2"
        call_res = client.call_tool("honua_query_features", {"where": "1=1"})
        assert call_res.structured_content == {"count": 3}
        assert client.list_resources().resources[0].uri == "honua://services/parcels"
        assert client.read_resource("honua://services/parcels").contents[0].text == '{"layers":[0]}'

        prompts = client.list_prompts(cursor="p-cur-1")
        assert prompts.next_cursor == "p-cur-2"
        assert prompts.prompts[0].name == "spatial_summary"
        assert prompts.prompts[0].arguments[0].required is True
        rendered = client.get_prompt("spatial_summary", {"layer": "parcels"})
        assert rendered.description == "Summarize spatial query results"
        assert rendered.messages[0].role == "user"
        assert rendered.messages[0].content.text == "Summarize layer parcels."
        with pytest.raises(ValueError, match="Prompt name must be a non-empty string"):
            client.get_prompt("   ")

        with pytest.raises(HonuaMcpError) as exc_info:
            client.call_tool("fail_rpc")
        assert exc_info.value.rpc_code == -32602
        client.terminate_session()
        assert client.session_id is None


@pytest.mark.anyio
async def test_async_mcp_client_lifecycle_and_size_bound() -> None:
    recorded: list[dict[str, Any]] = []
    config = McpClientConfig(endpoint_url="https://demo.honua.io/mcp")
    async with AsyncHonuaMcpClient(config, transport=httpx.MockTransport(_make_mcp_handler(recorded))) as client:
        assert (await client.initialize()).session_id == "mcp-sess-42"
        assert (await client.list_tools()).tools[0].name == "honua_query_features"
        assert (await client.call_tool("honua_query_features")).structured_content == {"count": 3}
        assert len((await client.list_resources()).resources) == 1
        assert len((await client.read_resource("honua://services/parcels")).contents) == 1
        prompts = await client.list_prompts()
        assert prompts.prompts[0].name == "spatial_summary"
        rendered = await client.get_prompt("spatial_summary", {"layer": "zoning"})
        assert rendered.messages[0].content.text == "Summarize layer zoning."
        with pytest.raises(ValueError, match="Prompt name must be a non-empty string"):
            await client.get_prompt("")
        await client.terminate_session()

    small_cfg = McpClientConfig(endpoint_url="https://demo.honua.io/mcp", max_response_bytes=64)
    async with AsyncHonuaMcpClient(small_cfg, transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"x" * 256))) as client:
        with pytest.raises(HonuaMcpError, match="exceeded maximum allowed size"):
            await client.list_tools()


class _UnbufferedSyncStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes], *, tail: str = "eof") -> None:
        self._chunks = chunks
        self._tail = tail

    def __iter__(self) -> Iterator[bytes]:
        yield from self._chunks
        if self._tail == "hang":
            raise AssertionError("Should have returned immediately upon matching SSE event before reading further!")


class _UnbufferedAsyncStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], *, tail: str = "eof") -> None:
        self._chunks = chunks
        self._tail = tail

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk
        if self._tail == "hang":
            raise AssertionError("Should have returned immediately upon matching SSE event before reading further!")


def test_unbuffered_streaming_error_receipt_and_incremental_sse_sync() -> None:
    cfg = McpClientConfig(endpoint_url="https://demo.honua.io/mcp")

    # Real unbuffered HTTP 500 stream must NOT raise httpx.ResponseNotRead when constructing receipt
    def unbuffered_500(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, stream=_UnbufferedSyncStream([b'{"detail":"boom"}']))

    with HonuaMcpClient(cfg, transport=httpx.MockTransport(unbuffered_500)) as client:
        with pytest.raises(HonuaMcpError, match="status 500") as exc_info:
            client.list_tools()
        assert exc_info.value.receipt is not None

    # Open-ended SSE stream returns immediately once matching request_id event arrives
    def keepalive_sse(req: httpx.Request) -> httpx.Response:
        rpc_id = json.loads(req.content.decode("utf-8"))["id"]
        frame = f'data: {{"jsonrpc":"2.0","id":{rpc_id},"result":{{"tools":[]}}}}\n\n'.encode()
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_UnbufferedSyncStream([frame], tail="hang"),
        )

    with HonuaMcpClient(cfg, transport=httpx.MockTransport(keepalive_sse)) as client:
        assert client.list_tools().tools == ()


@pytest.mark.anyio
async def test_unbuffered_streaming_error_receipt_and_incremental_sse_async() -> None:
    cfg = McpClientConfig(endpoint_url="https://demo.honua.io/mcp")

    def unbuffered_rpc_err(_req: httpx.Request) -> httpx.Response:
        payload = b'{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"streamed rpc err"}}'
        return httpx.Response(200, stream=_UnbufferedAsyncStream([payload]))

    async with AsyncHonuaMcpClient(cfg, transport=httpx.MockTransport(unbuffered_rpc_err)) as client:
        with pytest.raises(HonuaMcpError, match="streamed rpc err") as exc_info:
            await client.list_tools()
        assert exc_info.value.receipt is not None

    def keepalive_sse(req: httpx.Request) -> httpx.Response:
        rpc_id = json.loads(req.content.decode("utf-8"))["id"]
        frame = f'data: {{"jsonrpc":"2.0","id":{rpc_id},"result":{{"tools":[]}}}}\n\n'.encode()
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_UnbufferedAsyncStream([frame], tail="hang"),
        )

    async with AsyncHonuaMcpClient(cfg, transport=httpx.MockTransport(keepalive_sse)) as client:
        assert (await client.list_tools()).tools == ()


def test_mcp_error_paths_and_config_validation() -> None:
    cfg = McpClientConfig(
        endpoint_url="https://demo.honua.io/mcp",
        auth_provider=StaticAuthProvider({"X-API-Key": "tok"}),
        max_response_bytes=128,
    )
    with HonuaMcpClient(cfg, transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"{bad"))) as c:
        with pytest.raises(HonuaMcpError, match="malformed JSON-RPC"):
            c.list_tools()
    with HonuaMcpClient(cfg, transport=httpx.MockTransport(lambda _r: httpx.Response(200, headers={"Content-Length": "9999"}, content=b"{}"))) as c:
        with pytest.raises(HonuaMcpError, match="exceeded maximum allowed size"):
            c.list_tools()

    with pytest.raises(ValueError, match="non-empty"):
        McpClientConfig(endpoint_url="   ")
    with pytest.raises(ValueError):
        McpClientConfig(endpoint_url="http://demo.honua.io/mcp", api_key="secret")

    sse = 'data: {"jsonrpc":"2.0","id":7,"result":{"ok":true}}\n\n'
    assert extract_sse_jsonrpc_payload(sse, expected_id=7) == '{"jsonrpc":"2.0","id":7,"result":{"ok":true}}'
    assert extract_sse_jsonrpc_payload(sse, expected_id=99) is None


@pytest.mark.anyio
async def test_mcp_sse_enforces_byte_budget_before_line_buffering() -> None:
    small_cfg = McpClientConfig(endpoint_url="https://demo.honua.io/mcp", max_response_bytes=64)

    def unterminated_sync(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_UnbufferedSyncStream([b"data: " + b"x" * 40, b"x" * 40], tail="hang"),
        )

    with HonuaMcpClient(small_cfg, transport=httpx.MockTransport(unterminated_sync)) as sync_client:
        with pytest.raises(HonuaMcpError, match="exceeded maximum allowed size"):
            sync_client.list_tools()

    def unterminated_async(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_UnbufferedAsyncStream([b"data: " + b"x" * 40, b"x" * 40], tail="hang"),
        )

    async with AsyncHonuaMcpClient(small_cfg, transport=httpx.MockTransport(unterminated_async)) as async_client:
        with pytest.raises(HonuaMcpError, match="exceeded maximum allowed size"):
            await async_client.list_tools()
