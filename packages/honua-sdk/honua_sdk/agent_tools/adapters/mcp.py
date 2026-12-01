"""Model Context Protocol (MCP) server bridge for Honua governed agent tools."""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from honua_sdk.agent_tools._executor import ToolResult
from honua_sdk.agent_tools._safety import AgentSafetyPolicy
from honua_sdk.agent_tools._schemas import ToolSpec

from ._common import AdapterSource, ResolvedToolSource, ToolExecutor, resolve_tool_source

_JSON_TYPE_ANNOTATIONS: Mapping[str, Any] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "object": dict[str, Any],
}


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


def _to_native_call_result(payload: Mapping[str, Any]) -> Any:
    try:
        mcp_types = importlib.import_module("mcp.types")
    except ImportError:
        return dict(payload)
    call_result_cls = getattr(mcp_types, "CallToolResult", None)
    text_content_cls = getattr(mcp_types, "TextContent", None)
    if call_result_cls is None or text_content_cls is None:
        return dict(payload)
    content_items = [
        text_content_cls(type="text", text=str(item.get("text", "")))
        for item in payload.get("content", ())
        if isinstance(item, Mapping)
    ]
    return call_result_cls(
        content=content_items,
        isError=bool(payload.get("isError", False)),
        structuredContent=payload.get("structuredContent"),
    )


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


def _prop_annotation(prop_def: Mapping[str, Any]) -> Any:
    raw_type = str(prop_def.get("type", ""))
    if raw_type in _JSON_TYPE_ANNOTATIONS:
        return _JSON_TYPE_ANNOTATIONS[raw_type]
    if raw_type == "array":
        items = prop_def.get("items")
        if isinstance(items, Mapping):
            item_ann = _prop_annotation(items)
            return list[item_ann]  # type: ignore[valid-type]
        return list[Any]
    return Any


def _build_schema_signature(spec: ToolSpec) -> tuple[inspect.Signature, dict[str, Any]]:
    properties = spec.input_schema.get("properties", {})
    required = set(spec.input_schema.get("required", ()))
    params: list[inspect.Parameter] = []
    annotations: dict[str, Any] = {"return": dict[str, Any]}
    for prop_name, prop_def in properties.items():
        if not isinstance(prop_def, Mapping) or not prop_name.isidentifier():
            continue
        base_ann = _prop_annotation(prop_def)
        if prop_name in required:
            ann = base_ann
            default: Any = inspect.Parameter.empty
        else:
            ann = base_ann | None
            default = None
        annotations[prop_name] = ann
        params.append(
            inspect.Parameter(
                prop_name,
                kind=inspect.Parameter.KEYWORD_ONLY,
                default=default,
                annotation=ann,
            )
        )
    return inspect.Signature(parameters=params, return_annotation=dict[str, Any]), annotations


def _wrap_fastmcp_fn(handler: McpToolHandler) -> Callable[..., Awaitable[dict[str, Any]]]:
    required = set(handler.spec.input_schema.get("required", ()))

    async def _fn(**kwargs: Any) -> dict[str, Any]:
        filtered = {k: v for k, v in kwargs.items() if v is not None or k in required}
        return await handler.call(filtered)

    sig, annotations = _build_schema_signature(handler.spec)
    _fn.__name__ = handler.spec.name
    _fn.__doc__ = handler.spec.description
    _fn.__annotations__ = annotations
    _fn.__signature__ = sig  # type: ignore[attr-defined]
    return _fn


def _register_low_level_server(mcp_server: Any, handlers: Mapping[str, McpToolHandler]) -> None:
    async def _list_tools() -> list[Any]:
        return [_build_mcp_tool_descriptor(handler) for handler in handlers.values()]

    async def _call_tool(name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        handler = handlers.get(name)
        if handler is None:
            raise KeyError(f"Unknown Honua MCP tool: {name!r}")
        payload = await handler.call(arguments)
        return _to_native_call_result(payload)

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
