"""Shared governed toolkit resolution and execution bridges for AI framework adapters."""

from __future__ import annotations

import inspect
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal

import anyio

from honua_sdk._redaction import redact_document, redact_document_around_features, redact_text
from honua_sdk.agent_tools._arguments import authorize_call
from honua_sdk.agent_tools._executor import (
    _CAUGHT_ERRORS,
    HonuaAgentToolkit,
    ToolErrorDetail,
    ToolkitOptions,
    ToolResult,
    serialize_error,
)
from honua_sdk.agent_tools._mcp_models import McpCallToolResult
from honua_sdk.agent_tools._safety import LIMIT_ARGUMENTS, AgentSafetyPolicy, sanitize_data
from honua_sdk.agent_tools._schemas import ToolRegistry, ToolSpec
from honua_sdk.agent_tools._serialization import RowLimit
from honua_sdk.async_client import AsyncHonuaClient
from honua_sdk.client import HonuaClient
from honua_sdk.errors import FailureKind

AdapterSource = HonuaAgentToolkit | HonuaClient | AsyncHonuaClient | ToolRegistry
ToolExecutor = Callable[[str, Mapping[str, Any]], Any]
OutputFormat = Literal["json", "dict"]


@dataclass(frozen=True, slots=True)
class ResolvedToolSource:
    """Normalized governed tool catalog and sync/async invocation hooks."""

    specs: tuple[ToolSpec, ...]
    policy: AgentSafetyPolicy
    invoke_sync: Callable[[str, Mapping[str, Any]], ToolResult]
    invoke_async: Callable[[str, Mapping[str, Any]], Awaitable[ToolResult]]
    is_async_native: bool


def without_defaults(spec: ToolSpec, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Leave out the nulls that a framework fills in for optional arguments."""
    optional = set(spec.input_schema.get("properties", {})) - set(spec.input_schema.get("required", ()))
    return {name: value for name, value in arguments.items() if value is not None or name not in optional}


def _sanitize_error_detail(error: ToolErrorDetail | None) -> ToolErrorDetail | None:
    if error is None:
        return None
    clean_fields = tuple(
        dict(entry) for entry in (sanitize_data(item) for item in error.field_errors) if isinstance(entry, Mapping)
    )
    return ToolErrorDetail(
        code=error.code,
        kind=error.kind,
        message=redact_text(error.message),
        retryable=error.retryable,
        guidance=redact_text(error.guidance),
        transport_status=error.transport_status,
        retry_after_seconds=error.retry_after_seconds,
        correlation_id=error.correlation_id,
        field_errors=clean_fields,
    )


def _coerce_mcp_result(tool_name: str, answer: McpCallToolResult, policy: AgentSafetyPolicy) -> ToolResult:
    """Pass on what another MCP server returned: its data unchanged, and its failure as a failure."""
    if answer.is_error:
        explanation = " ".join(block.text for block in answer.content if block.text)
        if not explanation and answer.structured_content is not None:
            explanation = json.dumps(redact_document(answer.structured_content).value, default=str)
        error = ToolErrorDetail(
            code="tool_error",
            kind=FailureKind.UNKNOWN.value,
            message=redact_text(explanation) or f"Tool {tool_name!r} failed without an explanation.",
            retryable=False,
            guidance="Read the message, correct the call, and check the state of the server before you repeat it.",
        )
        refusal = ToolResult(tool=tool_name, ok=False, error=error)
        policy.enforce_response_budget(tool_name, refusal.to_dict())
        return refusal
    data = answer.structured_content
    if data is None:
        data = {"content": [dict(block.raw) for block in answer.content]}
    return ToolResult(
        tool=tool_name, ok=True, data=data, metadata={"response_bytes": policy.enforce_response_budget(tool_name, data)}
    )


def _coerce_tool_result(
    tool_name: str,
    raw: Any,
    policy: AgentSafetyPolicy,
) -> ToolResult:
    if isinstance(raw, McpCallToolResult):
        return _coerce_mcp_result(tool_name, raw, policy)
    is_result = isinstance(raw, ToolResult)
    metadata = raw.metadata if is_result and isinstance(raw.metadata, Mapping) else {}
    sanitized_data, masked_fields = redact_document_around_features(raw.data if is_result else raw)
    meta_dict, masked_metadata = redact_document_around_features(metadata)
    already_masked = meta_dict.get("redacted_fields")
    masked_names = [
        *(already_masked if isinstance(already_masked, list) else ()),
        *masked_fields,
        *(f"metadata.{name}" for name in masked_metadata),
    ]
    if masked_names:
        meta_dict["redacted_fields"] = masked_names
    if is_result:
        if raw.ok:
            meta_dict["response_bytes"] = policy.enforce_response_budget(tool_name, sanitized_data)
            return ToolResult(tool=raw.tool or tool_name, ok=True, data=sanitized_data, metadata=meta_dict)
        clean_err = _sanitize_error_detail(raw.error)
        err_result = ToolResult(
            tool=raw.tool or tool_name,
            ok=False,
            data=sanitized_data,
            error=clean_err,
            metadata=meta_dict,
        )
        policy.enforce_response_budget(tool_name, err_result.to_dict())
        return err_result
    byte_count = policy.enforce_response_budget(tool_name, sanitized_data)
    return ToolResult(
        tool=tool_name,
        ok=True,
        data=sanitized_data,
        metadata={"response_bytes": byte_count, **meta_dict},
    )


def _lowered_limit(sent: Mapping[str, Any], bounded: Mapping[str, Any]) -> int | None:
    """Return the limit that the policy put in place of a higher one that was *sent*."""
    limits = [RowLimit(sent[name], bounded[name]).when_lowered() for name in LIMIT_ARGUMENTS if name in bounded]
    return min((limit for limit in limits if limit is not None), default=None)


def _with_lowered_limit(result: ToolResult, limit: int | None) -> ToolResult:
    """Say in *result* that the policy lowered a limit of the call, as a toolkit does."""
    if not result.ok or limit is None:
        return result
    return replace(result, metadata={"applied_limit": limit, **result.metadata, "truncated": True})


def _registry_executors(
    registry: ToolRegistry,
    policy: AgentSafetyPolicy,
    executor: ToolExecutor | None,
) -> tuple[
    Callable[[str, Mapping[str, Any]], ToolResult],
    Callable[[str, Mapping[str, Any]], Awaitable[ToolResult]],
]:
    is_coro_fn = inspect.iscoroutinefunction(executor)

    def _run_sync(tool_name: str, arguments: Mapping[str, Any]) -> ToolResult:
        if executor is None:
            raise RuntimeError(
                f"Tool {tool_name!r} was exported from a ToolRegistry without a bound client or executor. "
                "Pass a HonuaAgentToolkit, HonuaClient, or options.executor to execute tools."
            )
        try:
            spec = registry.get(tool_name)
            bounded = authorize_call(policy, spec, arguments)
            limit = _lowered_limit(arguments, bounded)
            outcome = executor(tool_name, bounded)
            if inspect.isawaitable(outcome):
                if inspect.iscoroutine(outcome):
                    outcome.close()
                raise TypeError("Sync invocation received an awaitable executor; use the async entrypoint.")
            return _with_lowered_limit(_coerce_tool_result(tool_name, outcome, policy), limit)
        except _CAUGHT_ERRORS as exc:
            return ToolResult(tool=tool_name, ok=False, error=serialize_error(exc))

    async def _run_async(tool_name: str, arguments: Mapping[str, Any]) -> ToolResult:
        if executor is None:
            raise RuntimeError(
                f"Tool {tool_name!r} was exported from a ToolRegistry without a bound client or executor. "
                "Pass a HonuaAgentToolkit, AsyncHonuaClient, or options.executor to execute tools."
            )
        try:
            spec = registry.get(tool_name)
            bounded = authorize_call(policy, spec, arguments)
            limit = _lowered_limit(arguments, bounded)
            if is_coro_fn:
                outcome = await executor(tool_name, bounded)
            else:
                outcome = await anyio.to_thread.run_sync(executor, tool_name, bounded)
                if inspect.isawaitable(outcome):
                    outcome = await outcome
            return _with_lowered_limit(_coerce_tool_result(tool_name, outcome, policy), limit)
        except _CAUGHT_ERRORS as exc:
            return ToolResult(tool=tool_name, ok=False, error=serialize_error(exc))

    return _run_sync, _run_async


def _resolved_toolkit(toolkit: HonuaAgentToolkit) -> ResolvedToolSource:
    is_async_native = isinstance(toolkit._client, AsyncHonuaClient)

    async def _run_async(tool_name: str, arguments: Mapping[str, Any]) -> ToolResult:
        if is_async_native:
            return await toolkit.ainvoke(tool_name, arguments)
        return await anyio.to_thread.run_sync(toolkit.invoke, tool_name, arguments)

    return ResolvedToolSource(
        specs=toolkit.list_tools(),
        policy=toolkit.policy,
        invoke_sync=toolkit.invoke,
        invoke_async=_run_async,
        is_async_native=is_async_native,
    )


def resolve_tool_source(
    source: AdapterSource,
    *,
    policy: AgentSafetyPolicy | None = None,
    executor: ToolExecutor | None = None,
) -> ResolvedToolSource:
    """Resolve a toolkit, client, or registry into a policy-governed tool set.

    Only tools that can run are listed, so a registry without an *executor* lists none.
    A *policy* given with a toolkit narrows the toolkit's own policy and tools; it never
    widens them, and neither the toolkit nor its registry changes.
    """
    if isinstance(source, HonuaAgentToolkit):
        return _resolved_toolkit(source if policy is None else source._narrowed_by(policy))

    if isinstance(source, HonuaClient | AsyncHonuaClient):
        return _resolved_toolkit(HonuaAgentToolkit(source, ToolkitOptions(policy=policy or AgentSafetyPolicy())))

    if isinstance(source, ToolRegistry):
        active_policy = policy or AgentSafetyPolicy()
        run_sync, run_async = _registry_executors(source, active_policy, executor)
        is_async_native = inspect.iscoroutinefunction(executor)
        return ResolvedToolSource(
            specs=source.list_tools(active_policy) if executor is not None else (),
            policy=active_policy,
            invoke_sync=run_sync,
            invoke_async=run_async,
            is_async_native=is_async_native,
        )

    raise TypeError(
        "Expected HonuaAgentToolkit, HonuaClient, AsyncHonuaClient, or ToolRegistry; "
        f"got {type(source).__name__}."
    )


def format_tool_result(result: ToolResult, output_format: OutputFormat) -> str | dict[str, Any]:
    """Serialize a :class:`ToolResult` as JSON text or a structured dictionary."""
    if output_format == "dict":
        return result.to_dict()
    return result.to_json()


__all__ = [
    "AdapterSource",
    "OutputFormat",
    "ResolvedToolSource",
    "ToolExecutor",
    "format_tool_result",
    "resolve_tool_source",
]
