"""Shared governed toolkit resolution and execution bridges for AI framework adapters."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

import anyio

from honua_sdk._redaction import redact_document, redact_text
from honua_sdk.agent_tools._executor import (
    _CAUGHT_ERRORS,
    HonuaAgentToolkit,
    ToolErrorDetail,
    ToolkitOptions,
    ToolResult,
    serialize_error,
)
from honua_sdk.agent_tools._safety import AgentSafetyPolicy, sanitize_data
from honua_sdk.agent_tools._schemas import ToolRegistry, ToolSpec
from honua_sdk.async_client import AsyncHonuaClient
from honua_sdk.client import HonuaClient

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


def _coerce_tool_result(
    tool_name: str,
    raw: Any,
    policy: AgentSafetyPolicy,
) -> ToolResult:
    is_result = isinstance(raw, ToolResult)
    sanitized_data, masked_fields = redact_document(raw.data if is_result else raw, keep_features=True)
    redaction_notice = {"redacted_fields": list(masked_fields)} if masked_fields else {}
    if is_result:
        meta_dict = {**sanitize_data(raw.metadata), **redaction_notice}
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
        metadata={"response_bytes": byte_count, **redaction_notice},
    )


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
            bounded = policy.authorize(spec, arguments)
            outcome = executor(tool_name, bounded)
            if inspect.isawaitable(outcome):
                if inspect.iscoroutine(outcome):
                    outcome.close()
                raise TypeError("Sync invocation received an awaitable executor; use the async entrypoint.")
            return _coerce_tool_result(tool_name, outcome, policy)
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
            bounded = policy.authorize(spec, arguments)
            if is_coro_fn:
                outcome = await executor(tool_name, bounded)
            else:
                outcome = await anyio.to_thread.run_sync(executor, tool_name, bounded)
                if inspect.isawaitable(outcome):
                    outcome = await outcome
            return _coerce_tool_result(tool_name, outcome, policy)
        except _CAUGHT_ERRORS as exc:
            return ToolResult(tool=tool_name, ok=False, error=serialize_error(exc))

    return _run_sync, _run_async


def _toolkit_runners(
    toolkit: HonuaAgentToolkit,
) -> tuple[
    Callable[[str, Mapping[str, Any]], ToolResult],
    Callable[[str, Mapping[str, Any]], Awaitable[ToolResult]],
    bool,
]:
    is_async_native = isinstance(toolkit._client, AsyncHonuaClient)

    def _run_sync(tool_name: str, arguments: Mapping[str, Any]) -> ToolResult:
        return toolkit.invoke(tool_name, arguments)

    async def _run_async(tool_name: str, arguments: Mapping[str, Any]) -> ToolResult:
        if is_async_native:
            return await toolkit.ainvoke(tool_name, arguments)
        return await anyio.to_thread.run_sync(toolkit.invoke, tool_name, arguments)

    return _run_sync, _run_async, is_async_native


def resolve_tool_source(
    source: AdapterSource,
    *,
    policy: AgentSafetyPolicy | None = None,
    executor: ToolExecutor | None = None,
) -> ResolvedToolSource:
    """Resolve a toolkit, client, or registry into a policy-governed tool set."""
    if isinstance(source, HonuaAgentToolkit):
        active_policy = policy or source.policy
        specs = source.registry.list_tools(active_policy)
        toolkit = (
            source
            if policy is None
            else HonuaAgentToolkit(
                source._client,
                ToolkitOptions(policy=active_policy, registry=source.registry, admin_client=source._admin_client),
            )
        )
        run_sync, run_async, is_async_native = _toolkit_runners(toolkit)
        return ResolvedToolSource(
            specs=specs,
            policy=active_policy,
            invoke_sync=run_sync,
            invoke_async=run_async,
            is_async_native=is_async_native,
        )

    if isinstance(source, HonuaClient | AsyncHonuaClient):
        active_policy = policy or AgentSafetyPolicy()
        toolkit = HonuaAgentToolkit(source, ToolkitOptions(policy=active_policy))
        run_sync, run_async, is_async_native = _toolkit_runners(toolkit)
        return ResolvedToolSource(
            specs=toolkit.list_tools(),
            policy=active_policy,
            invoke_sync=run_sync,
            invoke_async=run_async,
            is_async_native=is_async_native,
        )

    if isinstance(source, ToolRegistry):
        active_policy = policy or AgentSafetyPolicy()
        run_sync, run_async = _registry_executors(source, active_policy, executor)
        is_async_native = inspect.iscoroutinefunction(executor)
        return ResolvedToolSource(
            specs=source.list_tools(active_policy),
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
