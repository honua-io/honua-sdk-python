"""What an MCP client sees, with the installed ``mcp`` package on both ends of the connection."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from honua_sdk.agent_tools import AgentSafetyPolicy, default_tool_registry
from honua_sdk.agent_tools.adapters import McpAdapterOptions, register_mcp_tools

pytest.importorskip("mcp")

from mcp.server.lowlevel import Server

try:
    from mcp.server import MCPServer as HighLevelServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as HighLevelServer

_EXECUTE = "honua_gp_execute"
_LIST = "honua_list_services"


async def _succeed_unless_geoprocessing(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == _EXECUTE:
        raise ValueError("process is not available")
    return {"tool": name, "arguments": arguments}


def _connect(server: Any) -> Any:
    try:
        from mcp import Client
    except ImportError:
        from mcp.shared.memory import create_connected_server_and_client_session

        return create_connected_server_and_client_session(getattr(server, "_mcp_server", server))
    return Client(server)


@pytest.fixture(params=[HighLevelServer, Server], ids=["high-level", "low-level"])
def ask(request: pytest.FixtureRequest) -> Callable[[Callable[[Any], Awaitable[Any]]], dict[str, Any]]:
    server = request.param("honua")
    policy = AgentSafetyPolicy(allow_mutations=True, confirmation_callback=lambda _request: True)
    register_mcp_tools(
        server,
        default_tool_registry(),
        options=McpAdapterOptions(policy=policy, executor=_succeed_unless_geoprocessing),
    )

    def _ask(question: Callable[[Any], Awaitable[Any]]) -> dict[str, Any]:
        async def _run() -> Any:
            async with _connect(server) as session:
                return await question(session)

        return asyncio.run(_run()).model_dump(by_alias=True, exclude_none=True)

    return _ask


def test_client_lists_every_tool_with_its_schema_title_and_hints(ask: Any) -> None:
    listed = {tool["name"]: tool for tool in ask(lambda session: session.list_tools())["tools"]}
    published = {
        name: {key: tool[key] for key in ("name", "title", "description", "inputSchema", "annotations")}
        for name, tool in listed.items()
    }
    assert published == {spec["name"]: spec for spec in default_tool_registry().to_mcp_tools()}
    assert published[_EXECUTE]["annotations"] == {"readOnlyHint": False, "destructiveHint": True}
    assert published[_LIST]["annotations"] == {"readOnlyHint": True, "destructiveHint": False}


def test_failed_call_is_an_error_result(ask: Any) -> None:
    result = ask(lambda session: session.call_tool(_EXECUTE, {"process_id": "geometry.buffer", "inputs": {}}))
    assert result["isError"] is True
    assert result["structuredContent"]["ok"] is False
    assert "process is not available" in result["content"][0]["text"]


def test_successful_call_returns_the_tool_result(ask: Any) -> None:
    arguments = {"service_id": "parcels", "layer_id": 0}
    result = ask(lambda session: session.call_tool("honua_query_features", arguments))
    assert result["isError"] is False
    assert result["structuredContent"]["data"] == {"tool": "honua_query_features", "arguments": arguments}


def test_unknown_tool_is_an_error_result(ask: Any) -> None:
    assert ask(lambda session: session.call_tool("honua_missing", {}))["isError"] is True


def _exchange(server: Any, question: Callable[[Any], Awaitable[Any]]) -> dict[str, Any]:
    async def _run() -> Any:
        async with _connect(server) as session:
            return await question(session)

    return asyncio.run(_run()).model_dump(by_alias=True, exclude_none=True)


def test_name_clash_is_refused_and_leaves_the_server_unchanged() -> None:
    server = HighLevelServer("honua")

    def _own_tool(town: str) -> str:
        return f"own {town}"

    server.add_tool(_own_tool, name="honua_list_scenes")
    before = _exchange(server, lambda session: session.list_tools())
    options = McpAdapterOptions(executor=_succeed_unless_geoprocessing)
    with pytest.raises(ValueError, match="honua_list_scenes"):
        register_mcp_tools(server, default_tool_registry(), options=options)
    assert _exchange(server, lambda session: session.list_tools()) == before
    result = _exchange(server, lambda session: session.call_tool("honua_list_scenes", {"town": "Hilo"}))
    assert result["content"][0]["text"] == "own Hilo"
