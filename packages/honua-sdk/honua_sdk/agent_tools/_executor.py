"""Safe, schema-driven tool runner over sync or async Honua Python clients."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from honua_sdk.async_client import AsyncHonuaClient
from honua_sdk.client import HonuaClient
from honua_sdk.errors import HonuaError
from honua_sdk.geoprocessing import GeoprocessingJobError, GeoprocessingTimeoutError

from ._admin_bridge import (
    AdminToolFilter,
    build_admin_operation_map,
    build_admin_raw_tool_schemas,
    invoke_admin_operation_async,
    invoke_admin_operation_sync,
)
from ._safety import (
    AgentSafetyPolicy,
    AgentSafetyViolation,
    SafetyViolationCode,
    SafetyViolationInfo,
    sanitize_data,
)
from ._schemas import ToolRegistry, ToolSpec, default_tool_registry
from ._serialization import (
    DispatchOutcome,
    ToolErrorDetail,
    ToolResult,
    cap_features_payload,
    optional_positive_int,
    optional_str_list,
    parse_gp_execute_args,
    query_feature_kwargs,
    require_int,
    require_str,
    serialize_error,
    serialize_scene_resolution,
    serialize_scene_summary,
    serialize_search_result,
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

_SyncHandler = Callable[[HonuaClient, Mapping[str, Any], int], DispatchOutcome]
_AsyncHandler = Callable[[AsyncHonuaClient, Mapping[str, Any], int], Awaitable[DispatchOutcome]]


def _sync_query_features(client: HonuaClient, args: Mapping[str, Any], max_features: int) -> DispatchOutcome:
    service_id, layer_id, kwargs = query_feature_kwargs(args, max_features)
    return cap_features_payload(client.query_features(service_id, layer_id, **kwargs), max_features)


def _sync_describe_layer(client: HonuaClient, args: Mapping[str, Any], max_features: int) -> DispatchOutcome:
    del max_features
    meta = client.feature_server(require_str(args, "service_id")).layer_metadata(require_int(args, "layer_id"))
    return DispatchOutcome(data=meta)


def _sync_list_services(client: HonuaClient, args: Mapping[str, Any], max_features: int) -> DispatchOutcome:
    del max_features
    folder = args.get("folder_name")
    return DispatchOutcome(data=client.list_services(folder_name=str(folder) if folder is not None else None))


def _sync_list_scenes(client: HonuaClient, args: Mapping[str, Any], max_features: int) -> DispatchOutcome:
    del max_features
    scenes = client.scenes().list_scenes(capabilities=optional_str_list(args, "capabilities"))
    return DispatchOutcome(data={"scenes": [serialize_scene_summary(item) for item in scenes]})


def _sync_resolve_scene(client: HonuaClient, args: Mapping[str, Any], max_features: int) -> DispatchOutcome:
    del max_features
    res = client.scenes().resolve_scene(
        require_str(args, "scene_id"),
        required_capabilities=optional_str_list(args, "required_capabilities"),
        include_terrain=bool(args.get("include_terrain", True)),
    )
    return DispatchOutcome(data=serialize_scene_resolution(res))


def _sync_sharing_search(client: HonuaClient, args: Mapping[str, Any], max_features: int) -> DispatchOutcome:
    start = optional_positive_int(args, "start", 1)
    num = min(optional_positive_int(args, "num", _DEFAULT_SEARCH_NUM), max_features)
    with client.portal() as sharing:
        page = sharing.search(require_str(args, "query"), start=start, num=num)
    return serialize_search_result(page, max_features)


def _sync_gp_list_processes(client: HonuaClient, args: Mapping[str, Any], max_features: int) -> DispatchOutcome:
    del args, max_features
    return DispatchOutcome(data=client.geoprocessing().processes())


def _sync_gp_execute(client: HonuaClient, args: Mapping[str, Any], max_features: int) -> DispatchOutcome:
    del max_features
    process_id, inputs, options, timeout = parse_gp_execute_args(args)
    gp = client.geoprocessing()
    job = gp.submit_request(process_id, inputs, options)
    if job.inline_results is None:
        job = gp.wait(job, timeout=timeout)
    if not job.succeeded:
        raise GeoprocessingJobError(job)
    return DispatchOutcome(
        data={
            "job_id": job.job_id,
            "status": job.status,
            "process_id": job.process_id or process_id,
            "results": gp.results(job),
        }
    )


async def _async_query_features(
    client: AsyncHonuaClient, args: Mapping[str, Any], max_features: int
) -> DispatchOutcome:
    service_id, layer_id, kwargs = query_feature_kwargs(args, max_features)
    return cap_features_payload(await client.query_features(service_id, layer_id, **kwargs), max_features)


async def _async_describe_layer(
    client: AsyncHonuaClient, args: Mapping[str, Any], max_features: int
) -> DispatchOutcome:
    del max_features
    meta = await client.feature_server(require_str(args, "service_id")).layer_metadata(require_int(args, "layer_id"))
    return DispatchOutcome(data=meta)


async def _async_list_services(
    client: AsyncHonuaClient, args: Mapping[str, Any], max_features: int
) -> DispatchOutcome:
    del max_features
    folder = args.get("folder_name")
    return DispatchOutcome(data=await client.list_services(folder_name=str(folder) if folder is not None else None))


async def _async_list_scenes(
    client: AsyncHonuaClient, args: Mapping[str, Any], max_features: int
) -> DispatchOutcome:
    del max_features
    scenes = await client.scenes().list_scenes(capabilities=optional_str_list(args, "capabilities"))
    return DispatchOutcome(data={"scenes": [serialize_scene_summary(item) for item in scenes]})


async def _async_resolve_scene(
    client: AsyncHonuaClient, args: Mapping[str, Any], max_features: int
) -> DispatchOutcome:
    del max_features
    res = await client.scenes().resolve_scene(
        require_str(args, "scene_id"),
        required_capabilities=optional_str_list(args, "required_capabilities"),
        include_terrain=bool(args.get("include_terrain", True)),
    )
    return DispatchOutcome(data=serialize_scene_resolution(res))


async def _async_sharing_search(
    client: AsyncHonuaClient, args: Mapping[str, Any], max_features: int
) -> DispatchOutcome:
    start = optional_positive_int(args, "start", 1)
    num = min(optional_positive_int(args, "num", _DEFAULT_SEARCH_NUM), max_features)
    async with client.portal() as sharing:
        page = await sharing.search(require_str(args, "query"), start=start, num=num)
    return serialize_search_result(page, max_features)


async def _async_gp_list_processes(
    client: AsyncHonuaClient, args: Mapping[str, Any], max_features: int
) -> DispatchOutcome:
    del args, max_features
    return DispatchOutcome(data=await client.geoprocessing().processes())


async def _async_gp_execute(
    client: AsyncHonuaClient, args: Mapping[str, Any], max_features: int
) -> DispatchOutcome:
    del max_features
    process_id, inputs, options, timeout = parse_gp_execute_args(args)
    gp = client.geoprocessing()
    job = await gp.submit_request(process_id, inputs, options)
    if job.inline_results is None:
        job = await gp.wait(job, timeout=timeout)
    if not job.succeeded:
        raise GeoprocessingJobError(job)
    return DispatchOutcome(
        data={
            "job_id": job.job_id,
            "status": job.status,
            "process_id": job.process_id or process_id,
            "results": await gp.results(job),
        }
    )


_SYNC_HANDLERS: Mapping[str, _SyncHandler] = {
    "honua_query_features": _sync_query_features,
    "honua_describe_layer": _sync_describe_layer,
    "honua_list_services": _sync_list_services,
    "honua_list_scenes": _sync_list_scenes,
    "honua_resolve_scene": _sync_resolve_scene,
    "honua_portal_search": _sync_sharing_search,
    "honua_gp_list_processes": _sync_gp_list_processes,
    "honua_gp_execute": _sync_gp_execute,
}

_ASYNC_HANDLERS: Mapping[str, _AsyncHandler] = {
    "honua_query_features": _async_query_features,
    "honua_describe_layer": _async_describe_layer,
    "honua_list_services": _async_list_services,
    "honua_list_scenes": _async_list_scenes,
    "honua_resolve_scene": _async_resolve_scene,
    "honua_portal_search": _async_sharing_search,
    "honua_gp_list_processes": _async_gp_list_processes,
    "honua_gp_execute": _async_gp_execute,
}


@dataclass(frozen=True, slots=True)
class ToolkitOptions:
    """Configuration options for :class:`HonuaAgentToolkit`."""

    policy: AgentSafetyPolicy = field(default_factory=AgentSafetyPolicy)
    registry: ToolRegistry | None = None
    admin_client: Any | None = None
    admin_filter: AdminToolFilter | None = None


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
        self._registry = opts.registry if opts.registry is not None else default_tool_registry()
        self._admin_ops: dict[str, str] = {}
        if opts.admin_client is not None or opts.admin_filter is not None:
            criteria = opts.admin_filter or AdminToolFilter(include_mutating=opts.policy.allow_mutations)
            self._registry.register_many(build_admin_raw_tool_schemas(criteria))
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
        self._policy.validate_origin(self._target_origin_url(tool_name), tool_name)
        return self._policy.authorize(spec, args_mapping)

    def _target_origin_url(self, tool_name: str) -> str:
        if tool_name not in self._admin_ops or self._admin_client is None:
            return str(self._client._base_url)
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
        sanitized = sanitize_data(outcome.data)
        byte_count = self._policy.enforce_response_budget(tool_name, sanitized)
        metadata: dict[str, Any] = {"response_bytes": byte_count}
        if outcome.truncated:
            metadata["truncated"] = True
        return ToolResult(tool=tool_name, ok=True, data=sanitized, metadata=metadata)

    def _dispatch_sync(self, tool_name: str, args: Mapping[str, Any]) -> DispatchOutcome:
        if tool_name in self._admin_ops:
            if self._admin_client is None:
                raise ValueError("Admin tool requires ToolkitOptions(admin_client=...) to execute.")
            data = invoke_admin_operation_sync(self._admin_client, self._admin_ops[tool_name], args)
            return DispatchOutcome(data=data)
        if not isinstance(self._client, HonuaClient):
            raise TypeError("invoke() requires a synchronous HonuaClient; use ainvoke() for AsyncHonuaClient.")
        handler = _SYNC_HANDLERS.get(tool_name)
        if handler is None:
            raise KeyError(tool_name)
        return handler(self._client, args, self._policy.max_features)

    async def _dispatch_async(self, tool_name: str, args: Mapping[str, Any]) -> DispatchOutcome:
        if tool_name in self._admin_ops:
            if self._admin_client is None:
                raise ValueError("Admin tool requires ToolkitOptions(admin_client=...) to execute.")
            data = await invoke_admin_operation_async(self._admin_client, self._admin_ops[tool_name], args)
            return DispatchOutcome(data=data)
        if not isinstance(self._client, AsyncHonuaClient):
            raise TypeError("ainvoke() requires an AsyncHonuaClient; use invoke() for HonuaClient.")
        handler = _ASYNC_HANDLERS.get(tool_name)
        if handler is None:
            raise KeyError(tool_name)
        return await handler(self._client, args, self._policy.max_features)


__all__ = [
    "HonuaAgentToolkit",
    "ToolErrorDetail",
    "ToolResult",
    "ToolkitOptions",
    "serialize_error",
]
