"""Safe, schema-driven tool runner over sync or async Honua Python clients."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Generator, Mapping
from copy import copy
from dataclasses import dataclass, field, replace
from typing import Any, cast

from honua_sdk._redaction import redact_document_around_features
from honua_sdk.async_client import AsyncHonuaClient
from honua_sdk.client import HonuaClient
from honua_sdk.errors import HonuaError
from honua_sdk.geoprocessing import GeoprocessingJob, GeoprocessingJobError, GeoprocessingTimeoutError, WaitOptions

from ._admin_bridge import (
    AdminToolFilter,
    build_admin_operation_map,
    build_admin_raw_tool_schemas,
    invoke_admin_operation_async,
    invoke_admin_operation_sync,
)
from ._arguments import authorize_call
from ._safety import (
    AgentSafetyPolicy,
    AgentSafetyViolation,
    SafetyViolationCode,
    SafetyViolationInfo,
)
from ._schemas import ToolRegistry, ToolSpec, default_tool_registry
from ._serialization import (
    DEFAULT_JOB_WAIT_SECONDS,
    DispatchOutcome,
    ToolErrorDetail,
    ToolResult,
    build_source_query_args,
    optional_positive_finite_float,
    optional_positive_int,
    optional_str_list,
    parse_gp_execute_args,
    require_int,
    require_str,
    serialize_error,
    serialize_job,
    serialize_layer_schema,
    serialize_query_result,
    serialize_scene_resolution,
    serialize_scene_summary,
    serialize_search_result,
    serialize_unfinished_job,
)

_CAUGHT_ERRORS = (
    HonuaError,
    GeoprocessingTimeoutError,
    TimeoutError,
    ValueError,
    TypeError,
    KeyError,
    OSError,
)
_DEFAULT_SEARCH_NUM = 25


@dataclass(slots=True)
class _CallContext:
    """Execution state and cleanup hooks shared across sync and async drivers."""

    client: Any
    max_features: int
    closers: list[Callable[[], Any]] = field(default_factory=list)


_ToolGenerator = Generator[Any, Any, DispatchOutcome]
_CoreHandler = Callable[[_CallContext, Mapping[str, Any]], _ToolGenerator]


def _drive_sync(gen: _ToolGenerator, closers: list[Callable[[], Any]]) -> DispatchOutcome:
    """Step a single-source tool generator synchronously and run registered closers."""
    try:
        pending = next(gen)
        while True:
            if inspect.isawaitable(pending):
                if inspect.iscoroutine(pending):
                    pending.close()
                raise TypeError("invoke() requires a synchronous HonuaClient; use ainvoke() for AsyncHonuaClient.")
            pending = gen.send(pending)
    except StopIteration as finished:
        return cast(DispatchOutcome, finished.value)
    finally:
        gen.close()
        for close in reversed(closers):
            close()


async def _drive_async(gen: _ToolGenerator, closers: list[Callable[[], Any]]) -> DispatchOutcome:
    """Step a single-source tool generator asynchronously and await registered closers."""
    try:
        pending = next(gen)
        while True:
            try:
                resolved = await pending if inspect.isawaitable(pending) else pending
            except _CAUGHT_ERRORS as error:
                pending = gen.throw(error)
            else:
                pending = gen.send(resolved)
    except StopIteration as finished:
        return cast(DispatchOutcome, finished.value)
    finally:
        gen.close()
        for close in reversed(closers):
            outcome = close()
            if inspect.isawaitable(outcome):
                await outcome


def _handle_query_features(ctx: _CallContext, args: Mapping[str, Any]) -> _ToolGenerator:
    service_id, layer_id, query, effective_limit = build_source_query_args(args, ctx.max_features)
    source = ctx.client.layer(service_id, layer_id)
    result = yield source.query(query)
    return serialize_query_result(result, effective_limit)


def _handle_describe_layer(ctx: _CallContext, args: Mapping[str, Any]) -> _ToolGenerator:
    source = ctx.client.layer(require_str(args, "service_id"), require_int(args, "layer_id"))
    schema = yield source.schema()
    return DispatchOutcome(data=serialize_layer_schema(schema))


def _handle_list_services(ctx: _CallContext, args: Mapping[str, Any]) -> _ToolGenerator:
    folder = args.get("folder_name")
    services = yield ctx.client.list_services(folder_name=str(folder) if folder is not None else None)
    return DispatchOutcome(data=services)


def _handle_list_scenes(ctx: _CallContext, args: Mapping[str, Any]) -> _ToolGenerator:
    scenes = yield ctx.client.scenes().list_scenes(capabilities=optional_str_list(args, "capabilities"))
    return DispatchOutcome(data={"scenes": [serialize_scene_summary(item) for item in scenes]})


def _handle_resolve_scene(ctx: _CallContext, args: Mapping[str, Any]) -> _ToolGenerator:
    res = yield ctx.client.scenes().resolve_scene(
        require_str(args, "scene_id"),
        required_capabilities=optional_str_list(args, "required_capabilities"),
        include_terrain=bool(args.get("include_terrain", True)),
    )
    return DispatchOutcome(data=serialize_scene_resolution(res))


def _handle_sharing_search(ctx: _CallContext, args: Mapping[str, Any]) -> _ToolGenerator:
    start = optional_positive_int(args, "start", 1)
    num = min(optional_positive_int(args, "num", _DEFAULT_SEARCH_NUM), ctx.max_features)
    sharing = ctx.client.portal()
    ctx.closers.append(sharing.close)
    page = yield sharing.search(require_str(args, "query"), start=start, num=num)
    return serialize_search_result(page, ctx.max_features)


def _handle_gp_list_processes(ctx: _CallContext, args: Mapping[str, Any]) -> _ToolGenerator:
    del args
    processes = yield ctx.client.geoprocessing().processes()
    return DispatchOutcome(data=processes)


def _handle_gp_execute(ctx: _CallContext, args: Mapping[str, Any]) -> _ToolGenerator:
    process_id, inputs, options, timeout = parse_gp_execute_args(args)
    gp = ctx.client.geoprocessing()
    submitted = yield gp.submit_request(process_id, inputs, options)
    job = submitted if submitted.process_id else replace(submitted, process_id=process_id)
    try:
        return (yield from _finish_job(gp, job, timeout))
    except GeoprocessingJobError:
        raise
    except (HonuaError, OSError) as error:
        if not job.job_id:
            raise
        return serialize_unfinished_job(job, str(error))


def _handle_gp_get_job(ctx: _CallContext, args: Mapping[str, Any]) -> _ToolGenerator:
    timeout = optional_positive_finite_float(args, "timeout_seconds", DEFAULT_JOB_WAIT_SECONDS)
    gp = ctx.client.geoprocessing()
    job = yield gp.job(require_str(args, "job_id"))
    return (yield from _finish_job(gp, job, timeout))


def _finish_job(gp: Any, job: GeoprocessingJob, timeout: float) -> _ToolGenerator:
    """Wait for *job* and return its outputs, or its state when it runs longer than *timeout* seconds."""
    finished = job
    if job.inline_results is None:
        try:
            finished = yield gp.wait_for_job(job, WaitOptions(timeout=timeout))
        except GeoprocessingTimeoutError as error:
            return serialize_unfinished_job(replace(job, status=error.job.status), str(error))
    if not finished.succeeded:
        raise GeoprocessingJobError(finished)
    results = yield gp.results(finished)
    return DispatchOutcome(data={**serialize_job(replace(job, status=finished.status)), "results": results})


_CORE_HANDLERS: Mapping[str, _CoreHandler] = {
    "honua_query_features": _handle_query_features,
    "honua_describe_layer": _handle_describe_layer,
    "honua_list_services": _handle_list_services,
    "honua_list_scenes": _handle_list_scenes,
    "honua_resolve_scene": _handle_resolve_scene,
    "honua_portal_search": _handle_sharing_search,
    "honua_gp_list_processes": _handle_gp_list_processes,
    "honua_gp_execute": _handle_gp_execute,
    "honua_gp_get_job": _handle_gp_get_job,
}


@dataclass(frozen=True, slots=True)
class ToolkitOptions:
    """Configuration options for :class:`HonuaAgentToolkit`."""

    policy: AgentSafetyPolicy = field(default_factory=AgentSafetyPolicy)
    registry: ToolRegistry | None = None
    admin_client: Any | None = None
    admin_filter: AdminToolFilter | None = None


def _client_follows_redirects(target_client: Any) -> bool:
    candidates = [target_client]
    inner = getattr(target_client, "_admin", None)
    if inner is not None:
        candidates.append(inner)
    for candidate in candidates:
        if bool(getattr(candidate, "_init_follow_redirects", False)):
            return True
        http_client = getattr(candidate, "_client", None)
        if bool(getattr(http_client, "follow_redirects", False)):
            return True
    return False


class HonuaAgentToolkit:
    """Safe, schema-driven tool runner over sync or async Honua Python clients."""

    def __init__(
        self,
        client: HonuaClient | AsyncHonuaClient,
        options: ToolkitOptions | None = None,
    ) -> None:
        opts = options or ToolkitOptions()
        self._client = client
        self._policy = opts.policy
        self._admin_client = opts.admin_client
        self._origin_policies: tuple[AgentSafetyPolicy, ...] = (opts.policy,)
        self._registry = opts.registry if opts.registry is not None else default_tool_registry()
        self._admin_ops: dict[str, str] = {}
        if opts.admin_client is not None or opts.admin_filter is not None:
            criteria = opts.admin_filter or AdminToolFilter(include_mutating=opts.policy.allow_mutations)
            self._registry = ToolRegistry((*self._registry.list_tools(), *build_admin_raw_tool_schemas(criteria)))
            self._admin_ops = build_admin_operation_map(criteria)

    @property
    def policy(self) -> AgentSafetyPolicy:
        """Return the active :class:`AgentSafetyPolicy`."""
        return self._policy

    @property
    def registry(self) -> ToolRegistry:
        """Return the active :class:`ToolRegistry`."""
        return self._registry

    def list_tools(self) -> tuple[ToolSpec, ...]:
        """Return all registered tools permitted by the active safety policy."""
        return self._registry.list_tools(self._policy)

    def to_openai_tools(self) -> list[dict[str, Any]]:
        """Export policy-permitted tools in OpenAI function-calling format."""
        return self._registry.to_openai_tools(self._policy)

    def to_anthropic_tools(self) -> list[dict[str, Any]]:
        """Export policy-permitted tools in Anthropic tool-use format."""
        return self._registry.to_anthropic_tools(self._policy)

    def to_mcp_tools(self) -> list[dict[str, Any]]:
        """Export policy-permitted tools in MCP tool format."""
        return self._registry.to_mcp_tools(self._policy)

    def _narrowed_by(self, policy: AgentSafetyPolicy) -> HonuaAgentToolkit:
        """Return a toolkit over the same tools that also enforces *policy*."""
        narrowed = copy(self)
        narrowed._policy = self._policy._narrowed_by(policy)
        narrowed._origin_policies = (*self._origin_policies, policy)
        return narrowed

    def invoke(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        """Execute a registered tool synchronously and return a structured :class:`ToolResult`."""
        try:
            bounded_args = self._prepare_call(tool_name, arguments)
            outcome = self._dispatch_sync(tool_name, bounded_args)
            return self._finalize_success(tool_name, outcome)
        except _CAUGHT_ERRORS as exc:
            return ToolResult(tool=tool_name, ok=False, error=serialize_error(exc))

    async def ainvoke(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        """Execute a registered tool asynchronously and return a structured :class:`ToolResult`."""
        try:
            bounded_args = self._prepare_call(tool_name, arguments)
            outcome = await self._dispatch_async(tool_name, bounded_args)
            return self._finalize_success(tool_name, outcome)
        except _CAUGHT_ERRORS as exc:
            return ToolResult(tool=tool_name, ok=False, error=serialize_error(exc))

    def _prepare_call(self, tool_name: str, arguments: Mapping[str, Any] | None) -> dict[str, Any]:
        spec = self._registry.get(tool_name)
        args_mapping: Mapping[str, Any] = {} if arguments is None else arguments
        if not isinstance(args_mapping, Mapping):
            raise TypeError("Tool arguments must be a mapping.")
        target_client = (
            self._admin_client
            if tool_name in self._admin_ops and self._admin_client is not None
            else self._client
        )
        if _client_follows_redirects(target_client):
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.SSRF_BLOCKED,
                    tool_name=tool_name,
                    message="Agent tool execution requires follow_redirects=False on the underlying HTTP client.",
                    guidance=(
                        "Configure HonuaClient or RawAdminClient with follow_redirects=False "
                        "to prevent redirect-based SSRF."
                    ),
                )
            )
        for policy in self._origin_policies:
            policy.validate_origin(self._target_origin_url(tool_name), tool_name)
        return authorize_call(self._policy, spec, args_mapping)

    def _target_origin_url(self, tool_name: str) -> str:
        if tool_name not in self._admin_ops or self._admin_client is None:
            return str(self._client.base_url)
        inner = getattr(self._admin_client, "_admin", None)
        base_url = getattr(inner, "_base_url", None) or getattr(self._admin_client, "_base_url", None)
        if base_url is None:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.ORIGIN_NOT_ALLOWED,
                    tool_name=tool_name,
                    message="Unable to determine target origin from configured admin_client.",
                    guidance="Use RawAdminClient or AsyncRawAdminClient bound to an explicit https:// base URL.",
                )
            )
        return str(base_url)

    def _finalize_success(self, tool_name: str, outcome: DispatchOutcome) -> ToolResult:
        sanitized, masked_fields = redact_document_around_features(outcome.data)
        byte_count = self._policy.enforce_response_budget(tool_name, sanitized)
        metadata: dict[str, Any] = {"response_bytes": byte_count}
        if outcome.truncated:
            metadata["truncated"] = True
        if masked_fields:
            metadata["redacted_fields"] = list(masked_fields)
        return ToolResult(tool=tool_name, ok=True, data=sanitized, metadata=metadata)

    def _dispatch_sync(self, tool_name: str, args: Mapping[str, Any]) -> DispatchOutcome:
        if tool_name in self._admin_ops:
            if self._admin_client is None:
                raise ValueError("Admin tool requires ToolkitOptions(admin_client=...) to execute.")
            data = invoke_admin_operation_sync(self._admin_client, self._admin_ops[tool_name], args)
            return DispatchOutcome(data=data)
        if not isinstance(self._client, HonuaClient):
            raise TypeError("invoke() requires a synchronous HonuaClient; use ainvoke() for AsyncHonuaClient.")
        handler = _CORE_HANDLERS.get(tool_name)
        if handler is None:
            raise KeyError(tool_name)
        ctx = _CallContext(client=self._client, max_features=self._policy.max_features)
        return _drive_sync(handler(ctx, args), ctx.closers)

    async def _dispatch_async(self, tool_name: str, args: Mapping[str, Any]) -> DispatchOutcome:
        if tool_name in self._admin_ops:
            if self._admin_client is None:
                raise ValueError("Admin tool requires ToolkitOptions(admin_client=...) to execute.")
            data = await invoke_admin_operation_async(self._admin_client, self._admin_ops[tool_name], args)
            return DispatchOutcome(data=data)
        if not isinstance(self._client, AsyncHonuaClient):
            raise TypeError("ainvoke() requires an AsyncHonuaClient; use invoke() for HonuaClient.")
        handler = _CORE_HANDLERS.get(tool_name)
        if handler is None:
            raise KeyError(tool_name)
        ctx = _CallContext(client=self._client, max_features=self._policy.max_features)
        return await _drive_async(handler(ctx, args), ctx.closers)


__all__ = [
    "HonuaAgentToolkit",
    "ToolErrorDetail",
    "ToolResult",
    "ToolkitOptions",
    "serialize_error",
]
