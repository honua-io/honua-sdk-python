"""Talk to a server of the installed ``mcp`` package through an in-memory client."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

pytest.importorskip("mcp")

from mcp.server.lowlevel import Server as LowLevelServer

try:
    from mcp.server import MCPServer as HighLevelServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as HighLevelServer

__all__ = ["HighLevelServer", "LowLevelServer", "exchange"]


def _connect(server: Any) -> Any:
    try:
        from mcp import Client
    except ImportError:
        from mcp.shared.memory import create_connected_server_and_client_session

        return create_connected_server_and_client_session(getattr(server, "_mcp_server", server))
    return Client(server)


def exchange(server: Any, question: Callable[[Any], Awaitable[Any]]) -> dict[str, Any]:
    """Ask *question* in a new client session and return the answer as the client received it."""

    async def _run() -> Any:
        async with _connect(server) as session:
            return await question(session)

    return asyncio.run(_run()).model_dump(by_alias=True, exclude_none=True)
