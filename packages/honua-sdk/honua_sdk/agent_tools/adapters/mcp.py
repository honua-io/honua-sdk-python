"""Model Context Protocol (MCP) server bridge for Honua governed agent tools."""

from __future__ import annotations

import importlib
import inspect
import keyword
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any

from honua_sdk.agent_tools._executor import ToolResult
from honua_sdk.agent_tools._safety import AgentSafetyPolicy
from honua_sdk.agent_tools._schemas import ToolSpec

from ._common import AdapterSource, ResolvedToolSource, ToolExecutor, resolve_tool_source

_RESERVED_PREFIXES = ("_", "model_")
"""How a parameter name cannot start when the server validates arguments with ``pydantic``."""

_HINTS_BY_TOOL_OPTION: Mapping[str, tuple[str, ...]] = {
    "name": (),  # A server without this option names the tool after the function.
    "title": ("title",),
    "description": ("description",),
    "annotations": ("readOnlyHint", "destructiveHint"),
}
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


class McpToolRegistration(tuple[str, ...]):
    """The names of the registered tools, in order, and the hints their server has no room for."""

    omitted_hints: tuple[str, ...]

    def __new__(cls, tool_names: Iterable[str], omitted_hints: Iterable[str] = ()) -> McpToolRegistration:
        """Create a registration of *tool_names* that lacks *omitted_hints*."""
        registration = super().__new__(cls, tool_names)
        registration.omitted_hints = tuple(omitted_hints)
        return registration


def _to_mcp_payload(result: ToolResult) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": result.to_json()}],
        "isError": not result.ok,
        "structuredContent": result.to_dict(),
    }


def _mcp_type(name: str) -> Any:
    """Return a type of the installed ``mcp`` package, or ``None`` when it is not installed."""
    try:
        mcp_types = importlib.import_module("mcp.types")
    except ImportError:
        return None
    return getattr(mcp_types, name, None)


def _to_native_call_result(payload: Mapping[str, Any]) -> Any:
    call_result_cls = _mcp_type("CallToolResult")
    text_content_cls = _mcp_type("TextContent")
    if call_result_cls is None or text_content_cls is None:
        return dict(payload)
    return call_result_cls(
        content=[text_content_cls(type="text", text=item["text"]) for item in payload["content"]],
        isError=payload["isError"],
        structuredContent=payload["structuredContent"],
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
    tool_cls = _mcp_type("Tool")
    return dict(handler.schema) if tool_cls is None else tool_cls(**handler.schema)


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


def _parameter_names(properties: Mapping[str, Any]) -> dict[str, str]:
    """Return a parameter name a server accepts for each property, keyed by property name."""
    names: dict[str, str] = {}
    for position, property_name in enumerate(properties):
        is_accepted = (
            property_name.isidentifier()
            and not keyword.iskeyword(property_name)
            and not property_name.startswith(_RESERVED_PREFIXES)
        )
        name = property_name if is_accepted else f"aliased_argument_{position}"
        while name != property_name and (name in properties or name in names.values()):
            name += "_"
        names[property_name] = name
    return names


def _with_alias(annotation: Any, property_name: str) -> Any:
    """Make a server that validates with ``pydantic`` read the argument under *property_name*."""
    try:
        pydantic = importlib.import_module("pydantic")
    except ImportError:
        return annotation
    return Annotated[annotation, pydantic.Field(alias=property_name)]


def _build_schema_signature(spec: ToolSpec, parameter_names: Mapping[str, str]) -> inspect.Signature:
    required = set(spec.input_schema.get("required", ()))
    parameters: list[inspect.Parameter] = []
    for property_name, definition in spec.input_schema.get("properties", {}).items():
        is_required = property_name in required
        annotation = _prop_annotation(definition) if isinstance(definition, Mapping) else Any
        if not is_required:
            annotation = annotation | None
        if parameter_names[property_name] != property_name:
            annotation = _with_alias(annotation, property_name)
        parameters.append(
            inspect.Parameter(
                parameter_names[property_name],
                kind=inspect.Parameter.KEYWORD_ONLY,
                default=inspect.Parameter.empty if is_required else None,
                annotation=annotation,
            )
        )
    return inspect.Signature(parameters, return_annotation=_mcp_type("CallToolResult") or dict[str, Any])


def _wrap_high_level_fn(handler: McpToolHandler) -> Callable[..., Awaitable[Any]]:
    required = set(handler.spec.input_schema.get("required", ()))
    parameter_names = _parameter_names(handler.spec.input_schema.get("properties", {}))
    property_names = {parameter: name for name, parameter in parameter_names.items()}

    async def _fn(**kwargs: Any) -> Any:
        arguments = {property_names.get(name, name): value for name, value in kwargs.items()}
        sent = {name: value for name, value in arguments.items() if value is not None or name in required}
        return _to_native_call_result(await handler.call(sent))

    signature = _build_schema_signature(handler.spec, parameter_names)
    _fn.__name__ = handler.spec.name
    _fn.__doc__ = handler.spec.description
    _fn.__annotations__ = {name: parameter.annotation for name, parameter in signature.parameters.items()}
    _fn.__annotations__["return"] = signature.return_annotation
    _fn.__signature__ = signature  # type: ignore[attr-defined]
    return _fn


def _high_level_tool_options(handler: McpToolHandler) -> dict[str, Any]:
    annotations_cls = _mcp_type("ToolAnnotations")
    hints = handler.schema["annotations"]
    return {
        "name": handler.spec.name,
        "title": handler.spec.title,
        "description": handler.spec.description,
        "annotations": dict(hints) if annotations_cls is None else annotations_cls(**hints),
    }


def _unsupported_tool_options(register_tool: Callable[..., Any]) -> list[str]:
    try:
        parameters = inspect.signature(register_tool).parameters
    except (TypeError, ValueError):
        return []
    if any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return []
    accepted = {name for name, parameter in parameters.items() if parameter.kind is not parameter.POSITIONAL_ONLY}
    return [option for option in _HINTS_BY_TOOL_OPTION if option not in accepted]


def _supported_tool_options(handler: McpToolHandler, unsupported: Iterable[str]) -> dict[str, Any]:
    return {option: value for option, value in _high_level_tool_options(handler).items() if option not in unsupported}


def _registration(handlers: Iterable[str], unsupported: Iterable[str]) -> McpToolRegistration:
    return McpToolRegistration(handlers, [hint for option in unsupported for hint in _HINTS_BY_TOOL_OPTION[option]])


def _registered_tool(mcp_server: Any, name: str) -> Any:
    tool_manager = getattr(mcp_server, "_tool_manager", None)
    return None if tool_manager is None else tool_manager.get_tool(name)


def _refuse_name_clashes(mcp_server: Any, tool_names: Iterable[str]) -> None:
    clashes = [name for name in tool_names if _registered_tool(mcp_server, name) is not None]
    if clashes:
        raise ValueError(
            f"The MCP server already has tools named {', '.join(clashes)}. No Honua tool was registered. "
            "Rename the existing tools, or leave these out with AgentSafetyPolicy.denied_tools."
        )


def _publish_exact_input_schema(mcp_server: Any, handler: McpToolHandler) -> None:
    """Replace the schema a high-level server derives from the signature, which has no descriptions or limits."""
    registered = _registered_tool(mcp_server, handler.spec.name)
    if registered is not None:
        registered.parameters = dict(handler.spec.input_schema)


def _register_low_level_server(mcp_server: Any, handlers: Mapping[str, McpToolHandler]) -> None:
    async def _list_tools() -> list[Any]:
        return [_build_mcp_tool_descriptor(handler) for handler in handlers.values()]

    async def _call_tool(name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        handler = handlers.get(name)
        if handler is None:
            raise KeyError(f"Unknown Honua MCP tool: {name!r}")
        return _to_native_call_result(await handler.call(arguments))

    if not callable(getattr(mcp_server, "add_request_handler", None)):
        mcp_server.list_tools()(_list_tools)
        mcp_server.call_tool()(_call_tool)
        return

    async def _handle_list_request(_context: Any, _params: Any) -> Any:
        return _mcp_type("ListToolsResult")(tools=await _list_tools())

    async def _handle_call_request(_context: Any, params: Any) -> Any:
        if params.name not in handlers:
            message = f"Unknown Honua MCP tool: {params.name!r}"
            return _mcp_type("CallToolResult")(
                content=[_mcp_type("TextContent")(type="text", text=message)],
                isError=True,
            )
        return await _call_tool(params.name, params.arguments)

    mcp_server.add_request_handler("tools/list", _mcp_type("PaginatedRequestParams"), _handle_list_request)
    mcp_server.add_request_handler("tools/call", _mcp_type("CallToolRequestParams"), _handle_call_request)


def register_mcp_tools(
    mcp_server: Any,
    source: AdapterSource,
    *,
    options: McpAdapterOptions | None = None,
) -> McpToolRegistration:
    """Mount governed Honua agent tools onto a high-level, low-level, or duck-typed MCP server.

    High-level servers are ``FastMCP`` (``mcp`` 1.x) and ``MCPServer`` (``mcp`` 2.x); the
    low-level one is ``mcp.server.lowlevel.Server``. Clients see each tool's full input schema
    and its read-only and destructive hints, and a refused or failed call has ``isError`` set.

    Returns the ordered tuple of registered tool names. Its ``omitted_hints`` names the metadata
    the server's registration function has no parameter for. Raises :class:`ValueError`, before
    registering anything, when a ``FastMCP`` or ``MCPServer`` already has a tool with one of the
    names. A duck-typed server applies its own rule for a repeated name.
    """
    handlers = create_mcp_tool_handlers(source, options=options)
    _refuse_name_clashes(mcp_server, handlers)
    add_tool = getattr(mcp_server, "add_tool", None)
    if callable(add_tool):
        unsupported = _unsupported_tool_options(add_tool)
        for handler in handlers.values():
            add_tool(_wrap_high_level_fn(handler), **_supported_tool_options(handler, unsupported))
            _publish_exact_input_schema(mcp_server, handler)
        return _registration(handlers, unsupported)

    has_tool_decorators = callable(getattr(mcp_server, "list_tools", None)) and callable(
        getattr(mcp_server, "call_tool", None)
    )
    if has_tool_decorators or callable(getattr(mcp_server, "add_request_handler", None)):
        _register_low_level_server(mcp_server, handlers)
        return McpToolRegistration(handlers)

    tool_decorator = getattr(mcp_server, "tool", None)
    if callable(tool_decorator):
        unsupported = _unsupported_tool_options(tool_decorator)
        for handler in handlers.values():
            tool_decorator(**_supported_tool_options(handler, unsupported))(_wrap_high_level_fn(handler))
        return _registration(handlers, unsupported)

    raise TypeError(
        "Unsupported mcp_server object. Expected a FastMCP or MCPServer exposing add_tool()/tool(), "
        "or an mcp.server.lowlevel.Server."
    )


__all__ = [
    "McpAdapterOptions",
    "McpToolHandler",
    "McpToolRegistration",
    "create_mcp_tool_handlers",
    "register_mcp_tools",
]
