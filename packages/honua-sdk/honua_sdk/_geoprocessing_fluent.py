"""Fluent vector geoprocessing mixins for HonuaGeoprocessing and AsyncHonuaGeoprocessing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ._geoprocessing_analytics_fluent import (
    _AsyncAnalyticsGeoprocessingMixin,
    _SyncAnalyticsGeoprocessingMixin,
)
from ._geoprocessing_chain import (
    AsyncGeoprocessingChain,
    ChainOptions,
    ChainRunResult,
    ChainStepResult,
    GeoprocessingChain,
    _AsyncGpRunner,
    _SyncGpRunner,
    initial_chain_state,
)
from ._geoprocessing_inputs import (
    CLIP_PROCESS_ID,
    ERASE_PROCESS_ID,
    INTERSECT_PROCESS_ID,
    UNION_PROCESS_ID,
    BufferOptions,
    DissolveOptions,
    JsonObject,
    LayerInput,
    OverlayInput,
    build_buffer_inputs,
    build_dissolve_inputs,
    build_overlay_inputs,
    resolve_buffer_call,
    resolve_dissolve_call,
)
from ._geoprocessing_lifecycle import ExecutionOptions
from .protocols._typed_responses import ProcessDescription, ProcessSummary, parse_process_list

__all__ = [
    "AsyncGeoprocessingChain",
    "BufferOptions",
    "ChainOptions",
    "ChainRunResult",
    "ChainStepResult",
    "DissolveOptions",
    "GeoprocessingChain",
    "LayerInput",
    "OverlayInput",
    "ProcessDescription",
    "ProcessSummary",
    "build_buffer_inputs",
    "build_dissolve_inputs",
]


@dataclass(frozen=True)
class _FluentCall:
    process_id: str
    inputs: Mapping[str, Any]
    execution: ExecutionOptions | None = None


def _run_fluent_sync(gp: _SyncGpRunner, call: _FluentCall) -> JsonObject:
    opts = call.execution or ExecutionOptions()
    job = gp.submit_request(call.process_id, call.inputs, opts.submission)
    terminal = gp._ensure_succeeded(gp.wait_for_job(job, opts.wait), opts)
    return gp.results(terminal)


async def _run_fluent_async(gp: _AsyncGpRunner, call: _FluentCall) -> JsonObject:
    opts = call.execution or ExecutionOptions()
    job = await gp.submit_request(call.process_id, call.inputs, opts.submission)
    terminal = gp._ensure_succeeded(await gp.wait_for_job(job, opts.wait), opts)
    return await gp.results(terminal)


class _SyncFluentGeoprocessingMixin(_SyncAnalyticsGeoprocessingMixin):
    """Typed process discovery, vector helpers, and fluent chain factory (sync)."""

    def list_processes(self: _SyncGpRunner) -> list[ProcessSummary]:
        """List available OGC API Processes as typed :class:`ProcessSummary` items."""
        return parse_process_list(self.processes())

    def describe_process(self: _SyncGpRunner, process_id: str) -> ProcessDescription:
        """Describe one OGC API Process as a typed :class:`ProcessDescription`."""
        return ProcessDescription.from_dict(self.describe(process_id))

    def buffer(
        self: _SyncGpRunner, input_layer: LayerInput, distance: float, options: BufferOptions | None = None
    ) -> JsonObject:
        """Buffer features in *input_layer* by *distance* (dispatched by layer reference kind)."""
        opts = options or BufferOptions()
        process_id, inputs = resolve_buffer_call(input_layer, distance, opts)
        return _run_fluent_sync(self, _FluentCall(process_id, inputs, opts.execution))

    def clip(
        self: _SyncGpRunner, input_layer: LayerInput, clip_layer: OverlayInput, options: ExecutionOptions | None = None
    ) -> JsonObject:
        """Clip *input_layer* against *clip_layer* via ``overlay.clip``."""
        inputs = build_overlay_inputs(input_layer, CLIP_PROCESS_ID, clip_layer)
        return _run_fluent_sync(self, _FluentCall(CLIP_PROCESS_ID, inputs, options))

    def dissolve(
        self: _SyncGpRunner,
        input_layer: LayerInput,
        *,
        fields: Sequence[str] | str | None = None,
        options: DissolveOptions | None = None,
    ) -> JsonObject:
        """Dissolve *input_layer* geometries (optionally grouped by *fields*)."""
        opts = options or DissolveOptions()
        process_id, inputs = resolve_dissolve_call(input_layer, fields=fields, options=opts)
        return _run_fluent_sync(self, _FluentCall(process_id, inputs, opts.execution))

    def intersect(
        self: _SyncGpRunner,
        input_layer: LayerInput,
        overlay_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Intersect *input_layer* with *overlay_layer* via ``overlay.intersect``."""
        inputs = build_overlay_inputs(input_layer, INTERSECT_PROCESS_ID, overlay_layer)
        return _run_fluent_sync(self, _FluentCall(INTERSECT_PROCESS_ID, inputs, options))

    def union(
        self: _SyncGpRunner,
        input_layer: LayerInput,
        overlay_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Union *input_layer* with *overlay_layer* via ``overlay.union``."""
        inputs = build_overlay_inputs(input_layer, UNION_PROCESS_ID, overlay_layer)
        return _run_fluent_sync(self, _FluentCall(UNION_PROCESS_ID, inputs, options))

    def erase(
        self: _SyncGpRunner, input_layer: LayerInput, erase_layer: OverlayInput, options: ExecutionOptions | None = None
    ) -> JsonObject:
        """Erase *erase_layer* from *input_layer* via ``overlay.erase``."""
        inputs = build_overlay_inputs(input_layer, ERASE_PROCESS_ID, erase_layer)
        return _run_fluent_sync(self, _FluentCall(ERASE_PROCESS_ID, inputs, options))

    def chain(self: _SyncGpRunner, input_layer: LayerInput, options: ChainOptions | None = None) -> GeoprocessingChain:
        """Start a fluent :class:`GeoprocessingChain` over *input_layer*."""
        return GeoprocessingChain(self, initial_chain_state(input_layer, options))


class _AsyncFluentGeoprocessingMixin(_AsyncAnalyticsGeoprocessingMixin):
    """Typed process discovery, vector helpers, and fluent chain factory (async)."""

    async def list_processes(self: _AsyncGpRunner) -> list[ProcessSummary]:
        """List available OGC API Processes as typed :class:`ProcessSummary` items."""
        return parse_process_list(await self.processes())

    async def describe_process(self: _AsyncGpRunner, process_id: str) -> ProcessDescription:
        """Describe one OGC API Process as a typed :class:`ProcessDescription`."""
        return ProcessDescription.from_dict(await self.describe(process_id))

    async def buffer(
        self: _AsyncGpRunner, input_layer: LayerInput, distance: float, options: BufferOptions | None = None
    ) -> JsonObject:
        """Buffer features in *input_layer* by *distance* (dispatched by layer reference kind)."""
        opts = options or BufferOptions()
        process_id, inputs = resolve_buffer_call(input_layer, distance, opts)
        return await _run_fluent_async(self, _FluentCall(process_id, inputs, opts.execution))

    async def clip(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        clip_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Clip *input_layer* against *clip_layer* via ``overlay.clip``."""
        inputs = build_overlay_inputs(input_layer, CLIP_PROCESS_ID, clip_layer)
        return await _run_fluent_async(self, _FluentCall(CLIP_PROCESS_ID, inputs, options))

    async def dissolve(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        *,
        fields: Sequence[str] | str | None = None,
        options: DissolveOptions | None = None,
    ) -> JsonObject:
        """Dissolve *input_layer* geometries (optionally grouped by *fields*)."""
        opts = options or DissolveOptions()
        process_id, inputs = resolve_dissolve_call(input_layer, fields=fields, options=opts)
        return await _run_fluent_async(self, _FluentCall(process_id, inputs, opts.execution))

    async def intersect(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        overlay_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Intersect *input_layer* with *overlay_layer* via ``overlay.intersect``."""
        inputs = build_overlay_inputs(input_layer, INTERSECT_PROCESS_ID, overlay_layer)
        return await _run_fluent_async(self, _FluentCall(INTERSECT_PROCESS_ID, inputs, options))

    async def union(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        overlay_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Union *input_layer* with *overlay_layer* via ``overlay.union``."""
        inputs = build_overlay_inputs(input_layer, UNION_PROCESS_ID, overlay_layer)
        return await _run_fluent_async(self, _FluentCall(UNION_PROCESS_ID, inputs, options))

    async def erase(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        erase_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Erase *erase_layer* from *input_layer* via ``overlay.erase``."""
        inputs = build_overlay_inputs(input_layer, ERASE_PROCESS_ID, erase_layer)
        return await _run_fluent_async(self, _FluentCall(ERASE_PROCESS_ID, inputs, options))

    def chain(
        self: _AsyncGpRunner, input_layer: LayerInput, options: ChainOptions | None = None
    ) -> AsyncGeoprocessingChain:
        """Start a fluent :class:`AsyncGeoprocessingChain` over *input_layer*."""
        return AsyncGeoprocessingChain(self, initial_chain_state(input_layer, options))
