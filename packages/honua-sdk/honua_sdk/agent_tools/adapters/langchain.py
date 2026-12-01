"""LangChain ``StructuredTool`` adapter for Honua governed agent tools."""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from honua_sdk.agent_tools._safety import AgentSafetyPolicy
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
    "langchain-core is required for to_langchain_tools(). "
    "Install it with:  pip install langchain-core"
)

_SCALAR_TYPE_MAP: Mapping[str, type[Any]] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
}


@dataclass(frozen=True, slots=True)
class LangChainAdapterOptions:
    """Configuration options for :func:`to_langchain_tools`."""

    policy: AgentSafetyPolicy | None = None
    executor: ToolExecutor | None = None
    output_format: OutputFormat = "json"
    tool_cls: Any | None = None


def _resolve_structured_tool_cls(custom_cls: Any | None) -> Any:
    if custom_cls is not None:
        return custom_cls
    try:
        tools_mod = importlib.import_module("langchain_core.tools")
    except ImportError as exc:
        raise ImportError(_INSTALL_HINT) from exc
    return tools_mod.StructuredTool


def _pascal_name(raw: str) -> str:
    return "".join(part[0].upper() + part[1:] for part in raw.replace("-", "_").split("_") if part)


def _schema_to_python_type(pydantic: Any, schema: Mapping[str, Any], name_hint: str) -> Any:
    raw_type = str(schema.get("type", ""))
    if raw_type in _SCALAR_TYPE_MAP:
        return _SCALAR_TYPE_MAP[raw_type]
    if raw_type == "array":
        items = schema.get("items")
        if isinstance(items, Mapping):
            item_type = _schema_to_python_type(pydantic, items, f"{name_hint}Item")
            return list[item_type]  # type: ignore[valid-type]
        return list[Any]
    if raw_type == "object":
        nested_props = schema.get("properties")
        if isinstance(nested_props, Mapping) and nested_props:
            return _create_pydantic_model(pydantic, f"{_pascal_name(name_hint)}Model", schema)
        return dict[str, Any]
    return Any


def _field_kwargs(prop_def: Mapping[str, Any]) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"description": str(prop_def.get("description", ""))}
    if isinstance(prop_def.get("minimum"), int | float):
        kwargs["ge"] = prop_def["minimum"]
    if isinstance(prop_def.get("maximum"), int | float):
        kwargs["le"] = prop_def["maximum"]
    return kwargs


def _create_pydantic_model(pydantic: Any, model_name: str, schema: Mapping[str, Any]) -> Any:
    properties = schema.get("properties", {})
    required = set(schema.get("required", ()))
    fields_spec: dict[str, Any] = {}
    for prop_name, prop_def in properties.items():
        if not isinstance(prop_def, Mapping):
            continue
        py_type = _schema_to_python_type(pydantic, prop_def, f"{model_name}_{prop_name}")
        fkwargs = _field_kwargs(prop_def)
        if prop_name in required:
            fields_spec[prop_name] = (py_type, pydantic.Field(..., **fkwargs))
        else:
            fields_spec[prop_name] = (py_type | None, pydantic.Field(default=None, **fkwargs))
    return pydantic.create_model(model_name, **fields_spec)


def _build_args_schema(spec: ToolSpec) -> Any:
    """Build a recursive Pydantic args model when ``pydantic`` is installed, else return the JSON Schema dict."""
    try:
        pydantic = importlib.import_module("pydantic")
    except ImportError:
        return dict(spec.input_schema)
    return _create_pydantic_model(pydantic, f"{_pascal_name(spec.name)}Args", spec.input_schema)


def _normalize_arg_value(value: Any) -> Any:
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return model_dump(exclude_none=True)
    if isinstance(value, list):
        return [_normalize_arg_value(item) for item in value]
    if isinstance(value, Mapping):
        return {k: _normalize_arg_value(v) for k, v in value.items() if v is not None}
    return value


def _strip_none_optional(spec: ToolSpec, kwargs: Mapping[str, Any]) -> dict[str, Any]:
    required = set(spec.input_schema.get("required", ()))
    return {
        k: _normalize_arg_value(v)
        for k, v in kwargs.items()
        if v is not None or k in required
    }


def _make_langchain_tool(
    spec: ToolSpec,
    resolved: ResolvedToolSource,
    opts: LangChainAdapterOptions,
) -> Any:
    tool_cls = _resolve_structured_tool_cls(opts.tool_cls)

    def _sync_call(**kwargs: Any) -> str | dict[str, Any]:
        result = resolved.invoke_sync(spec.name, _strip_none_optional(spec, kwargs))
        return format_tool_result(result, opts.output_format)

    async def _async_call(**kwargs: Any) -> str | dict[str, Any]:
        result = await resolved.invoke_async(spec.name, _strip_none_optional(spec, kwargs))
        return format_tool_result(result, opts.output_format)

    _sync_call.__name__ = spec.name
    _async_call.__name__ = spec.name
    metadata: dict[str, Any] = {
        "honua_effect": spec.effect.value,
        "honua_mutating": spec.mutating,
        "honua_tags": spec.tags,
        "input_schema": dict(spec.input_schema),
    }
    factory = getattr(tool_cls, "from_function", None)
    call_kwargs: dict[str, Any] = {
        "name": spec.name,
        "description": spec.description,
        "args_schema": _build_args_schema(spec),
        "coroutine": _async_call,
        "metadata": metadata,
    }
    if not resolved.is_async_native:
        call_kwargs["func"] = _sync_call
    if callable(factory):
        return factory(**call_kwargs)
    return tool_cls(**call_kwargs)


def to_langchain_tools(
    source: AdapterSource,
    *,
    options: LangChainAdapterOptions | None = None,
) -> list[Any]:
    """Convert governed Honua agent tools into LangChain ``StructuredTool`` instances.

    Requires ``langchain-core`` unless a duck-typed ``tool_cls`` is provided via
    :class:`LangChainAdapterOptions`. Preserves :class:`AgentSafetyPolicy` checks
    and JSON-Schema argument definitions on every invocation.
    """
    opts = options or LangChainAdapterOptions()
    _resolve_structured_tool_cls(opts.tool_cls)
    resolved = resolve_tool_source(source, policy=opts.policy, executor=opts.executor)
    return [_make_langchain_tool(spec, resolved, opts) for spec in resolved.specs]


__all__ = [
    "LangChainAdapterOptions",
    "to_langchain_tools",
]
