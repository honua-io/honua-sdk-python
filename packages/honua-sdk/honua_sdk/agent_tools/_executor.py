"""Safe, schema-driven tool runner over sync or async Honua Python clients."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Generator, Mapping
from copy import copy
from dataclasses import dataclass, field
from typing import Any, cast

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._redaction import redact_document_around_features
from honua_sdk._source_statistics import build_statistics_query, extract_count
from honua_sdk.async_client import AsyncHonuaClient
from honua_sdk.client import HonuaClient
from honua_sdk.errors import HonuaError
from honua_sdk.geoprocessing import GeoprocessingTimeoutError
from honua_sdk.models import Query, StatisticSpec
from honua_sdk.protocols._typed_responses import FeatureServerMetadata

from ._arguments import authorize_call
from ._job_tools import check_job, describe_process, execute_process, list_processes
from ._safety import (
    AgentSafetyPolicy,
    AgentSafetyViolation,
    SafetyViolationCode,
    SafetyViolationInfo,
)
from ._schemas import ToolRegistry, ToolSpec, default_tool_registry
from ._serialization import (
    DispatchOutcome,
    RowLimit,
    ToolErrorDetail,
    ToolResult,
    build_source_query_args,
    optional_bbox,
    optional_positive_int,
    optional_str_list,
    require_int,
    require_str,
    serialize_error,
    serialize_layer_schema,
    serialize_query_result,
    serialize_scene_resolution,
    serialize_scene_summary,
    serialize_search_result,
)

_CAUGHT_ERRORS = (HonuaError, GeoprocessingTimeoutError, TimeoutError, ValueError, TypeError, KeyError, OSError)
_DEFAULT_SEARCH_NUM = 25


@print_without_credentials
@dataclass(frozen=True, slots=True)
class _PreparedCall:
    """One permitted call with the arguments to run it with and the ones that the caller sent."""

    tool_name: str
    arguments: Mapping[str, Any]
    arguments_as_sent: Mapping[str, Any]


@print_without_credentials
@dataclass(slots=True)
class CallContext:
    """Execution state and cleanup hooks shared across sync and async drivers."""

    client: Any
    max_features: int
    arguments_as_sent: Mapping[str, Any]
    closers: list[Callable[[], Any]] = field(default_factory=list)


ToolGenerator = Generator[Any, Any, DispatchOutcome]
_CoreHandler = Callable[[CallContext, Mapping[str, Any]], ToolGenerator]


def _drive_sync(gen: ToolGenerator, closers: list[Callable[[], Any]]) -> DispatchOutcome:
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


async def _drive_async(gen: ToolGenerator, closers: list[Callable[[], Any]]) -> DispatchOutcome:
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


def _handle_query_features(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    service_id, layer_id, query, effective_limit = build_source_query_args(args, ctx.max_features)
    source = ctx.client.layer(service_id, layer_id)
    result = yield source.query(query)
    offset = query.pagination.offset or 0
    return serialize_query_result(result, RowLimit(ctx.arguments_as_sent.get("limit"), effective_limit, offset))


def _handle_list_layers(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    service_id = require_str(args, "service_id")
    raw_metadata = yield ctx.client.feature_server(service_id).metadata()
    metadata = (
        raw_metadata
        if isinstance(raw_metadata, FeatureServerMetadata)
        else FeatureServerMetadata.from_dict(raw_metadata)
    )
    layers = [
        {"id": ref.id, "name": ref.name, "geometry_type": ref.geometry_type}
        for ref in metadata.layers
    ]
    tables = [{"id": ref.id, "name": ref.name} for ref in metadata.tables]
    return DispatchOutcome(data={"service_id": service_id, "layers": layers, "tables": tables})


def _handle_layer_count(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    service_id = require_str(args, "service_id")
    layer_id = require_int(args, "layer_id")
    where = str(args["where"]) if args.get("where") is not None else None
    bbox = optional_bbox(args)
    query = Query(where=where, bbox=bbox, aggregation={"return_count_only": True})
    result = yield ctx.client.layer(service_id, layer_id).query(query)
    count = extract_count(f"{service_id}/{layer_id}", result)
    return DispatchOutcome(data={"service_id": service_id, "layer_id": layer_id, "count": count})


def _handle_layer_extent(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    service_id = require_str(args, "service_id")
    layer_id = require_int(args, "layer_id")
    schema = yield ctx.client.layer(service_id, layer_id).schema()
    extent = (
        {
            "xmin": schema.extent.xmin,
            "ymin": schema.extent.ymin,
            "xmax": schema.extent.xmax,
            "ymax": schema.extent.ymax,
        }
        if schema.extent is not None
        else None
    )
    payload: dict[str, Any] = {
        "service_id": service_id,
        "layer_id": layer_id,
        "srid": schema.srid,
        "extent": extent,
    }
    if schema.spatial_reference is not None:
        payload["spatialReference"] = dict(schema.spatial_reference)
    return DispatchOutcome(data=payload)


def _handle_layer_statistics(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    service_id = require_str(args, "service_id")
    layer_id = require_int(args, "layer_id")
    raw_stats = args.get("stats")
    if not isinstance(raw_stats, list) or not raw_stats:
        raise ValueError("Argument 'stats' must be a non-empty list of statistic specs.")
    specs = [
        StatisticSpec(
            field=str(item["field"]),
            statistic_type=item["statistic_type"],
            out_field=str(item["out_field"]) if item.get("out_field") is not None else None,
        )
        for item in raw_stats
    ]
    where = str(args["where"]) if args.get("where") is not None else None
    group_by = optional_str_list(args, "group_by")
    base_query = build_statistics_query(specs, group_by=group_by, where=where)
    bbox = optional_bbox(args)
    query = Query(where=base_query.where, bbox=bbox, aggregation=base_query.aggregation)
    result = yield ctx.client.layer(service_id, layer_id).query(query)
    rows = [dict(feature.properties) for feature in result.features]
    return DispatchOutcome(
        data={"service_id": service_id, "layer_id": layer_id, "rows": rows, "protocol": result.protocol}
    )


def _handle_describe_layer(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    source = ctx.client.layer(require_str(args, "service_id"), require_int(args, "layer_id"))
    schema = yield source.schema()
    return DispatchOutcome(data=serialize_layer_schema(schema))


def _handle_list_services(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    folder = args.get("folder_name")
    services = yield ctx.client.list_services(folder_name=str(folder) if folder is not None else None)
    return DispatchOutcome(data=services)


def _handle_list_scenes(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    scenes = yield ctx.client.scenes().list_scenes(capabilities=optional_str_list(args, "capabilities"))
    return DispatchOutcome(data={"scenes": [serialize_scene_summary(item) for item in scenes]})


def _handle_resolve_scene(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    res = yield ctx.client.scenes().resolve_scene(
        require_str(args, "scene_id"),
        required_capabilities=optional_str_list(args, "required_capabilities"),
        include_terrain=bool(args.get("include_terrain", True)),
    )
    return DispatchOutcome(data=serialize_scene_resolution(res))


def _handle_sharing_search(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    start = optional_positive_int(args, "start", 1)
    num = min(optional_positive_int(args, "num", _DEFAULT_SEARCH_NUM), ctx.max_features)
    sharing = ctx.client.portal()
    ctx.closers.append(sharing.close)
    page = yield sharing.search(require_str(args, "query"), start=start, num=num)
    return serialize_search_result(page, RowLimit(ctx.arguments_as_sent.get("num"), num))


_CORE_HANDLERS: Mapping[str, _CoreHandler] = {
    "honua_query_features": _handle_query_features,
    "honua_describe_layer": _handle_describe_layer,
    "honua_list_services": _handle_list_services,
    "honua_list_layers": _handle_list_layers,
    "honua_layer_count": _handle_layer_count,
    "honua_layer_extent": _handle_layer_extent,
    "honua_layer_statistics": _handle_layer_statistics,
    "honua_list_scenes": _handle_list_scenes,
    "honua_resolve_scene": _handle_resolve_scene,
    "honua_portal_search": _handle_sharing_search,
    "honua_gp_list_processes": list_processes,
    "honua_gp_describe_process": describe_process,
    "honua_gp_execute": execute_process,
    "honua_gp_get_job": check_job,
}

#: The capabilities that a server must not report as unavailable for a tool to be listed.
_NEEDED_CAPABILITIES: Mapping[str, tuple[str, ...]] = {
    "honua_query_features": ("query.features",),
    "honua_describe_layer": ("query.features",),
    "honua_list_layers": ("query.features",),
    "honua_layer_count": ("query.features",),
    "honua_layer_extent": ("query.features",),
    "honua_layer_statistics": ("query.features",),
    "honua_list_scenes": ("scene.catalog",),
    "honua_resolve_scene": ("scene.catalog",),
    "honua_portal_search": ("identity.portal-sharing",),
    "honua_gp_list_processes": ("process.ogc-api-processes",),
    "honua_gp_describe_process": ("process.ogc-api-processes",),
    "honua_gp_execute": ("process.ogc-api-processes", "jobs.runner"),
    "honua_gp_get_job": ("process.ogc-api-processes", "jobs.runner"),
}


@dataclass(frozen=True, slots=True)
class ToolkitOptions:
    """Configuration options for :class:`HonuaAgentToolkit`."""

    policy: AgentSafetyPolicy = field(default_factory=AgentSafetyPolicy)
    registry: ToolRegistry | None = None


def _client_follows_redirects(target_client: Any) -> bool:
    if bool(getattr(target_client, "_init_follow_redirects", False)):
        return True
    http_client = getattr(target_client, "_client", None)
    return bool(getattr(http_client, "follow_redirects", False))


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
        self._origin_policies: tuple[AgentSafetyPolicy, ...] = (opts.policy,)
        self._registry = opts.registry if opts.registry is not None else default_tool_registry()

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
        if _client_follows_redirects(self._client):
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.SSRF_BLOCKED,
                    tool_name=tool_name,
                    message="Agent tool execution requires follow_redirects=False on the underlying HTTP client.",
                    guidance=(
                        "Configure HonuaClient with follow_redirects=False "
                        "to prevent redirect-based SSRF."
                    ),
                )
            )
        for policy in self._origin_policies:
            policy.validate_origin(str(self._client.base_url), tool_name)
        return _PreparedCall(tool_name, authorize_call(self._policy, spec, args_mapping), args_mapping)

    def _finalize_success(self, tool_name: str, outcome: DispatchOutcome) -> ToolResult:
        sanitized, masked_fields = redact_document_around_features(outcome.data)
        try:
            byte_count = self._policy.enforce_response_budget(tool_name, sanitized)
        except AgentSafetyViolation as violation:
            if outcome.without_result is None:
                raise
            metadata = {"result_omitted": True, **violation.details}
            return ToolResult(tool=tool_name, ok=True, data=dict(outcome.without_result), metadata=metadata)
        metadata = {"response_bytes": byte_count}
        if outcome.shortened_to is not None:
            metadata["truncated"] = True
            metadata["applied_limit"] = outcome.shortened_to
        if masked_fields:
            metadata["redacted_fields"] = list(masked_fields)
        return ToolResult(tool=tool_name, ok=True, data=sanitized, metadata=metadata)

    def _dispatch_sync(self, call: _PreparedCall) -> DispatchOutcome:
        if not isinstance(self._client, HonuaClient):
            raise TypeError("invoke() requires a synchronous HonuaClient; use ainvoke() for AsyncHonuaClient.")
        handler = _CORE_HANDLERS.get(call.tool_name)
        if handler is None:
            raise KeyError(call.tool_name)
        ctx = CallContext(self._client, self._policy.max_features, call.arguments_as_sent)
        return _drive_sync(handler(ctx, call.arguments), ctx.closers)

    async def _dispatch_async(self, call: _PreparedCall) -> DispatchOutcome:
        if not isinstance(self._client, AsyncHonuaClient):
            raise TypeError("ainvoke() requires an AsyncHonuaClient; use invoke() for HonuaClient.")
        handler = _CORE_HANDLERS.get(call.tool_name)
        if handler is None:
            raise KeyError(call.tool_name)
        ctx = CallContext(self._client, self._policy.max_features, call.arguments_as_sent)
        return await _drive_async(handler(ctx, call.arguments), ctx.closers)


__all__ = [
    "HonuaAgentToolkit",
    "ToolErrorDetail",
    "ToolResult",
    "ToolkitOptions",
    "serialize_error",
]
