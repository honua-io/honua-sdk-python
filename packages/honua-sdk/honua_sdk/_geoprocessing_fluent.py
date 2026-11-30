"""Fluent vector geoprocessing mixins for HonuaGeoprocessing and AsyncHonuaGeoprocessing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ._geoprocessing_chain import (
    BUFFER_PROCESS_ID,
    CLIP_PROCESS_ID,
    DISSOLVE_PROCESS_ID,
    ERASE_PROCESS_ID,
    INTERSECT_PROCESS_ID,
    UNION_PROCESS_ID,
    AsyncGeoprocessingChain,
    BufferOptions,
    ChainOptions,
    ChainRunResult,
    ChainStepResult,
    DissolveOptions,
    GeoprocessingChain,
    JsonObject,
    LayerInput,
    OverlayInput,
    _AsyncGpRunner,
    _SyncGpRunner,
    coerce_layer_input,
    coerce_overlay_input,
    format_fields,
    format_number,
    initial_chain_state,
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


def build_buffer_inputs(layer: LayerInput, distance: float, options: BufferOptions | None = None) -> JsonObject:
    """Build wire inputs for ``analytics.buffer-aggregate`` from typed Python values."""
    opts = options or BufferOptions()
    inputs = coerce_layer_input(layer).to_inputs()
    inputs["distance"] = format_number(distance, "distance")
    inputs["unit"] = opts.unit
    inputs["dissolve"] = "true" if opts.dissolve else "false"
    group_by = format_fields(opts.group_by_fields)
    if group_by is not None:
        inputs["groupByFields"] = group_by
    return inputs


def build_dissolve_inputs(
    layer: LayerInput,
    fields: Sequence[str] | str | None = None,
    options: DissolveOptions | None = None,
) -> JsonObject:
    """Build wire inputs for ``analytics.buffer-aggregate-managed`` dissolve."""
    opts = options or DissolveOptions()
    inputs = coerce_layer_input(layer).to_inputs()
    inputs["distance"] = "0"
    inputs["unit"] = opts.unit
    inputs["dissolve"] = "true"
    group_by = format_fields(fields)
    if group_by is not None:
        inputs["groupByFields"] = group_by
    return inputs


def _build_overlay_inputs(layer: LayerInput, overlay_key: str, overlay: OverlayInput) -> JsonObject:
    inputs = coerce_layer_input(layer).to_inputs()
    inputs[overlay_key] = coerce_overlay_input(overlay)
    return inputs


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


class _SyncFluentGeoprocessingMixin:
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
        """Buffer features in *input_layer* by *distance* via ``analytics.buffer-aggregate``."""
        opts = options or BufferOptions()
        return _run_fluent_sync(
            self, _FluentCall(BUFFER_PROCESS_ID, build_buffer_inputs(input_layer, distance, opts), opts.execution)
        )

    def clip(
        self: _SyncGpRunner, input_layer: LayerInput, clip_layer: OverlayInput, options: ExecutionOptions | None = None
    ) -> JsonObject:
        """Clip *input_layer* against *clip_layer* via ``overlay.clip``."""
        return _run_fluent_sync(
            self, _FluentCall(CLIP_PROCESS_ID, _build_overlay_inputs(input_layer, "clip", clip_layer), options)
        )

    def dissolve(
        self: _SyncGpRunner,
        input_layer: LayerInput,
        *,
        fields: Sequence[str] | str | None = None,
        options: DissolveOptions | None = None,
    ) -> JsonObject:
        """Dissolve *input_layer* geometries (optionally grouped by *fields*)."""
        opts = options or DissolveOptions()
        return _run_fluent_sync(
            self, _FluentCall(DISSOLVE_PROCESS_ID, build_dissolve_inputs(input_layer, fields, opts), opts.execution)
        )

    def intersect(
        self: _SyncGpRunner,
        input_layer: LayerInput,
        overlay_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Intersect *input_layer* with *overlay_layer* via ``overlay.intersect``."""
        return _run_fluent_sync(
            self,
            _FluentCall(INTERSECT_PROCESS_ID, _build_overlay_inputs(input_layer, "overlay", overlay_layer), options),
        )

    def union(
        self: _SyncGpRunner,
        input_layer: LayerInput,
        overlay_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Union *input_layer* with *overlay_layer* via ``overlay.union``."""
        return _run_fluent_sync(
            self, _FluentCall(UNION_PROCESS_ID, _build_overlay_inputs(input_layer, "overlay", overlay_layer), options)
        )

    def erase(
        self: _SyncGpRunner, input_layer: LayerInput, erase_layer: OverlayInput, options: ExecutionOptions | None = None
    ) -> JsonObject:
        """Erase *erase_layer* from *input_layer* via ``overlay.erase``."""
        return _run_fluent_sync(
            self, _FluentCall(ERASE_PROCESS_ID, _build_overlay_inputs(input_layer, "erase", erase_layer), options)
        )

    def chain(self: _SyncGpRunner, input_layer: LayerInput, options: ChainOptions | None = None) -> GeoprocessingChain:
        """Start a fluent :class:`GeoprocessingChain` over *input_layer*."""
        return GeoprocessingChain(self, initial_chain_state(input_layer, options))


class _AsyncFluentGeoprocessingMixin:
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
        """Buffer features in *input_layer* by *distance* via ``analytics.buffer-aggregate``."""
        opts = options or BufferOptions()
        return await _run_fluent_async(
            self, _FluentCall(BUFFER_PROCESS_ID, build_buffer_inputs(input_layer, distance, opts), opts.execution)
        )

    async def clip(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        clip_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Clip *input_layer* against *clip_layer* via ``overlay.clip``."""
        return await _run_fluent_async(
            self, _FluentCall(CLIP_PROCESS_ID, _build_overlay_inputs(input_layer, "clip", clip_layer), options)
        )

    async def dissolve(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        *,
        fields: Sequence[str] | str | None = None,
        options: DissolveOptions | None = None,
    ) -> JsonObject:
        """Dissolve *input_layer* geometries (optionally grouped by *fields*)."""
        opts = options or DissolveOptions()
        return await _run_fluent_async(
            self, _FluentCall(DISSOLVE_PROCESS_ID, build_dissolve_inputs(input_layer, fields, opts), opts.execution)
        )

    async def intersect(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        overlay_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Intersect *input_layer* with *overlay_layer* via ``overlay.intersect``."""
        return await _run_fluent_async(
            self,
            _FluentCall(INTERSECT_PROCESS_ID, _build_overlay_inputs(input_layer, "overlay", overlay_layer), options),
        )

    async def union(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        overlay_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Union *input_layer* with *overlay_layer* via ``overlay.union``."""
        return await _run_fluent_async(
            self, _FluentCall(UNION_PROCESS_ID, _build_overlay_inputs(input_layer, "overlay", overlay_layer), options)
        )

    async def erase(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        erase_layer: OverlayInput,
        options: ExecutionOptions | None = None,
    ) -> JsonObject:
        """Erase *erase_layer* from *input_layer* via ``overlay.erase``."""
        return await _run_fluent_async(
            self, _FluentCall(ERASE_PROCESS_ID, _build_overlay_inputs(input_layer, "erase", erase_layer), options)
        )

    def chain(
        self: _AsyncGpRunner, input_layer: LayerInput, options: ChainOptions | None = None
    ) -> AsyncGeoprocessingChain:
        """Start a fluent :class:`AsyncGeoprocessingChain` over *input_layer*."""
        return AsyncGeoprocessingChain(self, initial_chain_state(input_layer, options))
