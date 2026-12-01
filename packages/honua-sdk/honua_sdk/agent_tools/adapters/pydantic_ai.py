"""PydanticAI tool adapter for Honua governed agent tools."""

from __future__ import annotations

import importlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from honua_sdk.agent_tools._safety import AgentSafetyPolicy, ToolEffect
from honua_sdk.agent_tools._schemas import ToolSpec

from ._common import (
    AdapterSource,
    OutputFormat,
    ResolvedToolSource,
    ToolExecutor,
    format_tool_result,
    resolve_tool_source,
)

_INSTALL_HINT = (
    "pydantic-ai is required for to_pydantic_ai_tools(). "
    "Install it with:  pip install pydantic-ai"
)


@dataclass(frozen=True, slots=True)
class PydanticAiAdapterOptions:
    """Configuration options for :func:`to_pydantic_ai_tools`."""

    policy: AgentSafetyPolicy | None = None
    executor: ToolExecutor | None = None
    output_format: OutputFormat = "dict"
    tool_cls: Any | None = None


@dataclass(frozen=True, slots=True)
class PydanticAiToolDefinition:
    """Zero-dependency PydanticAI-compatible tool descriptor backed by Honua safety policies."""

    name: str
    description: str
    input_schema: Mapping[str, Any]
    effect: ToolEffect
    mutating: bool
    tags: tuple[str, ...]
    handler: Callable[..., Awaitable[str | dict[str, Any]]]

    def to_pydantic_ai_tool(self, *, tool_cls: Any | None = None) -> Any:
        """Instantiate a ``pydantic_ai.Tool`` (or duck-typed *tool_cls*) from this definition."""
        cls = _resolve_pydantic_ai_tool_cls(tool_cls)
        from_schema = getattr(cls, "from_schema", None)
        if callable(from_schema):
            return from_schema(
                function=self.handler,
                name=self.name,
                description=self.description,
                json_schema=dict(self.input_schema),
            )
        return cls(
            self.handler,
            name=self.name,
            description=self.description,
            takes_ctx=False,
        )


def _resolve_pydantic_ai_tool_cls(custom_cls: Any | None) -> Any:
    if custom_cls is not None:
        return custom_cls
    try:
        mod = importlib.import_module("pydantic_ai")
    except ImportError as exc:
        raise ImportError(_INSTALL_HINT) from exc
    tool_cls = getattr(mod, "Tool", None)
    if tool_cls is None:
        tools_mod = importlib.import_module("pydantic_ai.tools")
        tool_cls = tools_mod.Tool
    return tool_cls


def _build_definition(
    spec: ToolSpec,
    resolved: ResolvedToolSource,
    output_format: OutputFormat,
) -> PydanticAiToolDefinition:
    async def _call(**kwargs: Any) -> str | dict[str, Any]:
        result = await resolved.invoke_async(spec.name, kwargs)
        return format_tool_result(result, output_format)

    _call.__name__ = spec.name
    _call.__doc__ = spec.description
    return PydanticAiToolDefinition(
        name=spec.name,
        description=spec.description,
        input_schema=dict(spec.input_schema),
        effect=spec.effect,
        mutating=spec.mutating,
        tags=spec.tags,
        handler=_call,
    )


def build_pydantic_ai_tool_definitions(
    source: AdapterSource,
    *,
    options: PydanticAiAdapterOptions | None = None,
) -> list[PydanticAiToolDefinition]:
    """Build zero-dependency PydanticAI tool definitions preserving Honua safety policies."""
    opts = options or PydanticAiAdapterOptions()
    resolved = resolve_tool_source(source, policy=opts.policy, executor=opts.executor)
    return [_build_definition(spec, resolved, opts.output_format) for spec in resolved.specs]


def to_pydantic_ai_tools(
    source: AdapterSource,
    *,
    options: PydanticAiAdapterOptions | None = None,
) -> list[Any]:
    """Convert governed Honua agent tools into ``pydantic_ai.Tool`` instances.

    Requires ``pydantic-ai`` unless a duck-typed ``tool_cls`` is supplied via
    :class:`PydanticAiAdapterOptions`.
    """
    opts = options or PydanticAiAdapterOptions()
    tool_cls = _resolve_pydantic_ai_tool_cls(opts.tool_cls)
    definitions = build_pydantic_ai_tool_definitions(source, options=opts)
    return [defn.to_pydantic_ai_tool(tool_cls=tool_cls) for defn in definitions]


__all__ = [
    "PydanticAiAdapterOptions",
    "PydanticAiToolDefinition",
    "build_pydantic_ai_tool_definitions",
    "to_pydantic_ai_tools",
]
