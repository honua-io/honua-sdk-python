"""Model Context Protocol (MCP) server bridge for Honua governed agent tools."""

from __future__ import annotations

import importlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from honua_sdk.agent_tools._executor import ToolResult
from honua_sdk.agent_tools._safety import AgentSafetyPolicy
from honua_sdk.agent_tools._schemas import ToolSpec

from ._common import AdapterSource, ResolvedToolSource, ToolExecutor, resolve_tool_source


@dataclass(frozen=True, slots=True)
class McpAdapterOptions:
    """Configuration options for MCP tool handler creation and server registration."""

    policy: AgentSafetyPolicy | None = None
    executor: ToolExecutor | None = None


@dataclass(frozen=True, slots=True)
class McpToolHandler:
    """Governed async handler and MCP schema descriptor for one Honua tool."""

    spec: ToolSpec
    schema: Mapping[str, Any]
    call: Callable[[Mapping[str, Any] | None], Awaitable[dict[str, Any]]]


def _to_mcp_payload(result: ToolResult) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": result.to_json()}],
        "isError": not result.ok,
        "structuredContent": result.to_dict(),
    }


def _build_mcp_handler(spec: ToolSpec, resolved: ResolvedToolSource) -> McpToolHandler:
    async def _handle(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        args = {} if arguments is None else dict(arguments)
        result = await resolved.invoke_async(spec.name, args)
        return _to_mcp_payload(result)

    _handle.__name__ = spec.name
    _handle.__doc__ = spec.description
    return McpToolHandler(spec=spec, schema=spec.to_mcp(), call=_handle)


def create_mcp_tool_handlers(
    source: AdapterSource,
    *,
    options: McpAdapterOptions | None = None,
) -> dict[str, McpToolHandler]:
    """Create governed async MCP tool handlers keyed by tool name with zero hard dependencies."""
    opts = options or McpAdapterOptions()
    resolved = resolve_tool_source(source, policy=opts.policy, executor=opts.executor)
    return {spec.name: _build_mcp_handler(spec, resolved) for spec in resolved.specs}


def _build_mcp_tool_descriptor(handler: McpToolHandler) -> Any:
    try:
        mcp_types = importlib.import_module("mcp.types")
    except ImportError:
        return dict(handler.schema)
    tool_cls = getattr(mcp_types, "Tool", None)
    if tool_cls is None:
        return dict(handler.schema)
    return tool_cls(
        name=handler.spec.name,
        description=handler.spec.description,
        inputSchema=dict(handler.spec.input_schema),
    )


def _wrap_fastmcp_fn(handler: McpToolHandler) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def _fn(**kwargs: Any) -> dict[str, Any]:
        return await handler.call(kwargs)

    _fn.__name__ = handler.spec.name
    _fn.__doc__ = handler.spec.description
    return _fn


def _register_low_level_server(mcp_server: Any, handlers: Mapping[str, McpToolHandler]) -> None:
    async def _list_tools() -> list[Any]:
        return [_build_mcp_tool_descriptor(handler) for handler in handlers.values()]

    async def _call_tool(name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        handler = handlers.get(name)
        if handler is None:
            raise KeyError(f"Unknown Honua MCP tool: {name!r}")
        return await handler.call(arguments)

    mcp_server.list_tools()(_list_tools)
    mcp_server.call_tool()(_call_tool)


def register_mcp_tools(
    mcp_server: Any,
    source: AdapterSource,
    *,
    options: McpAdapterOptions | None = None,
) -> tuple[str, ...]:
    """Mount governed Honua agent tools onto a ``FastMCP``, ``mcp.server.Server``, or duck-typed MCP server.

    Returns the ordered tuple of registered tool names.
    """
    handlers = create_mcp_tool_handlers(source, options=options)
    add_tool = getattr(mcp_server, "add_tool", None)
    if callable(add_tool):
        for handler in handlers.values():
            add_tool(
                _wrap_fastmcp_fn(handler),
                name=handler.spec.name,
                description=handler.spec.description,
            )
        return tuple(handlers)

    if callable(getattr(mcp_server, "list_tools", None)) and callable(getattr(mcp_server, "call_tool", None)):
        _register_low_level_server(mcp_server, handlers)
        return tuple(handlers)

    tool_decorator = getattr(mcp_server, "tool", None)
    if callable(tool_decorator):
        for handler in handlers.values():
            tool_decorator(name=handler.spec.name, description=handler.spec.description)(_wrap_fastmcp_fn(handler))
        return tuple(handlers)

    raise TypeError(
        "Unsupported mcp_server object. Expected a FastMCP server exposing add_tool()/tool() "
        "or an mcp.server.Server exposing list_tools()/call_tool()."
    )


__all__ = [
    "McpAdapterOptions",
    "McpToolHandler",
    "create_mcp_tool_handlers",
    "register_mcp_tools",
]
