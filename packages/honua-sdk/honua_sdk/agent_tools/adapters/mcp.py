"""Model Context Protocol (MCP) server bridge for Honua governed agent tools."""

from __future__ import annotations

import importlib
import inspect
import keyword
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any, ClassVar

from honua_sdk.agent_tools._executor import ToolResult
from honua_sdk.agent_tools._safety import AgentSafetyPolicy
from honua_sdk.agent_tools._schemas import ToolSpec

from ._common import AdapterSource, ResolvedToolSource, ToolExecutor, resolve_tool_source, without_defaults

_RESERVED_PREFIXES = ("_", "model_")
"""How a parameter name cannot start when the server validates arguments with ``pydantic``."""

_HINTS_BY_TOOL_OPTION: Mapping[str, tuple[str, ...]] = {
    "name": (),  # A server without this option names the tool after the function.
    "title": ("title",),
    "description": ("description",),
    "annotations": ("readOnlyHint", "destructiveHint"),
}
_REQUEST_TYPES: Mapping[str, str] = {"tools/list": "ListToolsRequest", "tools/call": "CallToolRequest"}
"""The types that ``mcp`` 1.x keys its handlers by."""

_PARAMS_TYPES: Mapping[str, str] = {"tools/list": "PaginatedRequestParams", "tools/call": "CallToolRequestParams"}
"""The parameters that ``mcp`` 2.x reads for each method."""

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
    parameter_names = _parameter_names(handler.spec.input_schema.get("properties", {}))
    property_names = {parameter: name for name, parameter in parameter_names.items()}

    async def _fn(_as_sent: Mapping[str, Any] | None = None, **parameters: Any) -> Any:
        # A server that reads the signature passes parameters; the others pass what the client sent.
        arguments = _as_sent
        if arguments is None:
            named = {property_names.get(name, name): value for name, value in parameters.items()}
            arguments = without_defaults(handler.spec, named)
        return _to_native_call_result(await handler.call(arguments))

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
    _refuse_repeated_names(name for name in tool_names if _registered_tool(mcp_server, name) is not None)


def _refuse_repeated_names(tool_names: Iterable[str]) -> None:
    repeated = ", ".join(tool_names)
    if repeated:
        raise ValueError(
            f"The MCP server already has tools named {repeated}. "
            "Rename them, or leave the Honua tools out with AgentSafetyPolicy.denied_tools."
        )


class _ArgumentsAsSent(dict[str, Any]):
    """The argument model of a high-level server that leaves every check to the tool.

    The model a server derives from the signature drops an unknown argument and converts a
    mistyped one, so the tool would run a call that the client did not write.
    """

    model_fields: ClassVar[Mapping[str, Any]] = {}

    @classmethod
    def model_validate(cls, arguments: Mapping[str, Any]) -> _ArgumentsAsSent:
        return cls(arguments)

    def model_dump_one_level(self) -> dict[str, Any]:
        return {"_as_sent": dict(self)}


def _use_exact_input_schema(mcp_server: Any, handler: McpToolHandler) -> None:
    """Publish the tool's own schema, which has descriptions and limits, and check calls against it only."""
    registered = _registered_tool(mcp_server, handler.spec.name)
    if registered is not None:
        registered.parameters = dict(handler.spec.input_schema)
        registered.fn_metadata.arg_model = _ArgumentsAsSent


_Forward = Callable[[], Awaitable[Any]]
"""Pass the current request on to the handler that the server already had."""

_Answer = Callable[[_Forward | None, Any], Awaitable[Any]]
"""Answer a request from its parameters, or with what the server's own handler returns."""


def _is_low_level_server(mcp_server: Any) -> bool:
    return callable(getattr(mcp_server, "add_request_handler", None)) or isinstance(
        getattr(mcp_server, "request_handlers", None), dict
    )


def _answer_requests(mcp_server: Any, method: str, answer: _Answer) -> None:
    """Let *answer* handle every *method* request, with the server's own handler behind it."""
    if not callable(getattr(mcp_server, "add_request_handler", None)):
        request_type = _mcp_type(_REQUEST_TYPES[method])
        own_handler = mcp_server.request_handlers.get(request_type)

        async def _handle_request(request: Any) -> Any:
            async def _forward() -> Any:
                return (await own_handler(request)).root

            params = getattr(request, "params", None)
            return _mcp_type("ServerResult")(await answer(_forward if own_handler else None, params))

        mcp_server.request_handlers[request_type] = _handle_request
        return

    entry = mcp_server.get_request_handler(method)

    async def _handle_params(context: Any, params: Any) -> Any:
        async def _forward() -> Any:
            return await entry.handler(context, params)

        return await answer(_forward if entry else None, params)

    params_type = entry.params_type if entry else _mcp_type(_PARAMS_TYPES[method])
    mcp_server.add_request_handler(method, params_type, _handle_params)


def _register_low_level_server(mcp_server: Any, handlers: Mapping[str, McpToolHandler]) -> None:
    """Add the tools after the ones the server has. Calls to its own tools still reach its own handler."""

    async def _list_tools(forward: _Forward | None, _params: Any) -> Any:
        list_result = _mcp_type("ListToolsResult")
        page = list_result(tools=[]) if forward is None else list_result.model_validate(await forward())
        _refuse_repeated_names(tool.name for tool in page.tools if tool.name in handlers)
        if getattr(page, "nextCursor", None) or getattr(page, "next_cursor", None):
            return page
        added = [_build_mcp_tool_descriptor(handler) for handler in handlers.values()]
        return page.model_copy(update={"tools": [*page.tools, *added]})

    async def _call_tool(forward: _Forward | None, params: Any) -> Any:
        handler = handlers.get(params.name)
        if handler is not None:
            return _to_native_call_result(await handler.call(params.arguments))
        if forward is not None:
            return await forward()
        message = f"Unknown Honua MCP tool: {params.name!r}"
        return _mcp_type("CallToolResult")(content=[_mcp_type("TextContent")(type="text", text=message)], isError=True)

    _answer_requests(mcp_server, "tools/list", _list_tools)
    _answer_requests(mcp_server, "tools/call", _call_tool)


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
    Tools that the server already has stay listed and callable.

    Returns the ordered tuple of registered tool names. Its ``omitted_hints`` names the metadata
    the server's registration function has no parameter for. Raises :class:`ValueError`, before
    registering anything, when a ``FastMCP`` or ``MCPServer`` already has a tool with one of the
    names. A low-level server names its tools only when a client asks, so there the request to
    list them fails instead. A duck-typed server applies its own rule for a repeated name.
    """
    handlers = create_mcp_tool_handlers(source, options=options)
    _refuse_name_clashes(mcp_server, handlers)
    add_tool = getattr(mcp_server, "add_tool", None)
    if callable(add_tool):
        unsupported = _unsupported_tool_options(add_tool)
        for handler in handlers.values():
            add_tool(_wrap_high_level_fn(handler), **_supported_tool_options(handler, unsupported))
            _use_exact_input_schema(mcp_server, handler)
        return _registration(handlers, unsupported)

    if _is_low_level_server(mcp_server):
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
