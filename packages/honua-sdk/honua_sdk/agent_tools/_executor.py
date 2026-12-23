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
    RowLimit,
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


@dataclass(frozen=True, slots=True)
class _PreparedCall:
    """One permitted call with the arguments to run it with and the ones that the caller sent."""

    tool_name: str
    arguments: Mapping[str, Any]
    arguments_as_sent: Mapping[str, Any]


@dataclass(slots=True)
class _CallContext:
    """Execution state and cleanup hooks shared across sync and async drivers."""

    client: Any
    max_features: int
    arguments_as_sent: Mapping[str, Any]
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
    return serialize_query_result(result, RowLimit(ctx.arguments_as_sent.get("limit"), effective_limit))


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
    return serialize_search_result(page, RowLimit(ctx.arguments_as_sent.get("num"), num))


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
        job = yield from _wait_for_end(gp, job, WaitOptions(timeout=timeout))
        return (yield from _read_outputs(gp, job))
    except GeoprocessingJobError:
        raise
    except (HonuaError, OSError) as error:
        if not job.job_id:
            raise
        return _report_unfinished_job(job, error)


def _handle_gp_get_job(ctx: _CallContext, args: Mapping[str, Any]) -> _ToolGenerator:
    timeout = optional_positive_finite_float(args, "timeout_seconds", DEFAULT_JOB_WAIT_SECONDS)
    gp = ctx.client.geoprocessing()
    job = yield gp.job(require_str(args, "job_id"))
    try:
        job = yield from _wait_for_end(gp, job, WaitOptions(timeout=timeout, dismiss_on_cancel=False))
    except GeoprocessingTimeoutError as error:
        return _report_unfinished_job(job, error)
    return (yield from _read_outputs(gp, job))


def _wait_for_end(
    gp: Any, job: GeoprocessingJob, options: WaitOptions
) -> Generator[Any, Any, GeoprocessingJob]:
    finished = job if job.inline_results is not None else (yield gp.wait_for_job(job, options))
    if not finished.succeeded:
        raise GeoprocessingJobError(finished)
    return replace(job, status=finished.status)


def _read_outputs(gp: Any, job: GeoprocessingJob) -> _ToolGenerator:
    results = yield gp.results(job)
    return DispatchOutcome(data={**serialize_job(job), "results": results})


def _report_unfinished_job(job: GeoprocessingJob, error: Exception) -> DispatchOutcome:
    last_seen = error.job if isinstance(error, GeoprocessingTimeoutError) else job
    return serialize_unfinished_job(replace(job, status=last_seen.status), str(error))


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

#: The capabilities that a server must not report as unavailable for a tool to be listed.
_NEEDED_CAPABILITIES: Mapping[str, tuple[str, ...]] = {
    "honua_query_features": ("query.features",),
    "honua_describe_layer": ("query.features",),
    "honua_list_scenes": ("scene.catalog",),
    "honua_resolve_scene": ("scene.catalog",),
    "honua_portal_search": ("identity.portal-sharing",),
    "honua_gp_list_processes": ("process.ogc-api-processes",),
    "honua_gp_execute": ("process.ogc-api-processes", "jobs.runner"),
    "honua_gp_get_job": ("process.ogc-api-processes", "jobs.runner"),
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
        """Return the registered tools that the policy permits and that this toolkit and its server can run."""
        return tuple(spec for spec in self._registry.list_tools(self._policy) if self._can_run(spec.name))

    def to_openai_tools(self) -> list[dict[str, Any]]:
        """Export policy-permitted tools in OpenAI function-calling format."""
        return [spec.to_openai() for spec in self.list_tools()]

    def to_anthropic_tools(self) -> list[dict[str, Any]]:
        """Export policy-permitted tools in Anthropic tool-use format."""
        return [spec.to_anthropic() for spec in self.list_tools()]

    def to_mcp_tools(self) -> list[dict[str, Any]]:
        """Export policy-permitted tools in MCP tool format."""
        return [spec.to_mcp() for spec in self.list_tools()]

    def _can_run(self, tool_name: str) -> bool:
        if tool_name in self._admin_ops:
            return self._admin_client is not None
        discovered = self._client.discovered_capabilities
        reported = discovered.features if discovered is not None else {}
        needed = _NEEDED_CAPABILITIES.get(tool_name, ())
        return tool_name in _CORE_HANDLERS and all(reported.get(capability, True) for capability in needed)

    def _narrowed_by(self, policy: AgentSafetyPolicy) -> HonuaAgentToolkit:
        """Return a toolkit over the same tools that also enforces *policy*."""
        narrowed = copy(self)
        narrowed._policy = self._policy._narrowed_by(policy)
        narrowed._origin_policies = (*self._origin_policies, policy)
        return narrowed

    def invoke(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        """Execute a registered tool synchronously and return a structured :class:`ToolResult`."""
        try:
            outcome = self._dispatch_sync(self._prepare_call(tool_name, arguments))
            return self._finalize_success(tool_name, outcome)
        except _CAUGHT_ERRORS as exc:
            return ToolResult(tool=tool_name, ok=False, error=serialize_error(exc))

    async def ainvoke(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        """Execute a registered tool asynchronously and return a structured :class:`ToolResult`."""
        try:
            outcome = await self._dispatch_async(self._prepare_call(tool_name, arguments))
            return self._finalize_success(tool_name, outcome)
        except _CAUGHT_ERRORS as exc:
            return ToolResult(tool=tool_name, ok=False, error=serialize_error(exc))

    def _prepare_call(self, tool_name: str, arguments: Mapping[str, Any] | None) -> _PreparedCall:
        spec = self._registry.get(tool_name)
        args_mapping: Mapping[str, Any] = {} if arguments is None else arguments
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
        return _PreparedCall(tool_name, authorize_call(self._policy, spec, args_mapping), args_mapping)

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
        if outcome.shortened_to is not None:
            metadata["truncated"] = True
            metadata["applied_limit"] = outcome.shortened_to
        if masked_fields:
            metadata["redacted_fields"] = list(masked_fields)
        return ToolResult(tool=tool_name, ok=True, data=sanitized, metadata=metadata)

    def _dispatch_sync(self, call: _PreparedCall) -> DispatchOutcome:
        if call.tool_name in self._admin_ops:
            if self._admin_client is None:
                raise ValueError("Admin tool requires ToolkitOptions(admin_client=...) to execute.")
            data = invoke_admin_operation_sync(self._admin_client, self._admin_ops[call.tool_name], call.arguments)
            return DispatchOutcome(data=data)
        if not isinstance(self._client, HonuaClient):
            raise TypeError("invoke() requires a synchronous HonuaClient; use ainvoke() for AsyncHonuaClient.")
        handler = _CORE_HANDLERS.get(call.tool_name)
        if handler is None:
            raise KeyError(call.tool_name)
        ctx = _CallContext(self._client, self._policy.max_features, call.arguments_as_sent)
        return _drive_sync(handler(ctx, call.arguments), ctx.closers)

    async def _dispatch_async(self, call: _PreparedCall) -> DispatchOutcome:
        if call.tool_name in self._admin_ops:
            if self._admin_client is None:
                raise ValueError("Admin tool requires ToolkitOptions(admin_client=...) to execute.")
            data = await invoke_admin_operation_async(
                self._admin_client, self._admin_ops[call.tool_name], call.arguments
            )
            return DispatchOutcome(data=data)
        if not isinstance(self._client, AsyncHonuaClient):
            raise TypeError("ainvoke() requires an AsyncHonuaClient; use invoke() for HonuaClient.")
        handler = _CORE_HANDLERS.get(call.tool_name)
        if handler is None:
            raise KeyError(call.tool_name)
        ctx = _CallContext(self._client, self._policy.max_features, call.arguments_as_sent)
        return await _drive_async(handler(ctx, call.arguments), ctx.closers)


__all__ = [
    "HonuaAgentToolkit",
    "ToolErrorDetail",
    "ToolResult",
    "ToolkitOptions",
    "serialize_error",
]
