"""Fluent immutable vector geoprocessing chain builders."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Protocol, Self, Unpack

from ._geoprocessing_analytics_fluent import _AnalyticsChainMixin, _FluentCall
from ._geoprocessing_chain_run import (
    ChainOptions,
    ChainProgram,
    ChainRunConfig,
    ChainRunOptions,
    ChainRunResult,
    ChainState,
    PlannedStep,
    drive_async,
    drive_sync,
    run_chain,
)
from ._geoprocessing_inputs import (
    BUFFER_PROCESS_ID,
    CLIP_PROCESS_ID,
    DISSOLVE_PROCESS_ID,
    ERASE_PROCESS_ID,
    INTERSECT_PROCESS_ID,
    UNION_PROCESS_ID,
    BufferOptions,
    DissolveOptions,
    JsonObject,
    LayerInput,
    OverlayInput,
    buffer_params,
    coerce_layer_input,
    coerce_overlay_input,
    dissolve_params,
)
from ._geoprocessing_lifecycle import CommittedSinkReceipt, ExecutionOptions, SubmissionOptions, WaitOptions
from ._geoprocessing_models import ArtifactReference, CrsReference, LayerReference, StorageLayerId
from ._geoprocessing_results import LayerDestination

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .geoprocessing import GeoprocessingJob

_DEFAULT_TARGET_SRID = 4326


def initial_chain_state(input_layer: LayerInput, options: ChainOptions | None) -> ChainState:
    """Resolve the initial immutable state for a new geoprocessing chain."""
    opts = options or ChainOptions()
    initial = coerce_layer_input(input_layer, crs=opts.crs)
    initial_crs = initial.output_crs or initial.crs
    if opts.crs is not None and initial_crs is not None and opts.crs != initial_crs:
        raise ValueError(
            f"ChainOptions.crs ({opts.crs.code}) conflicts with input LayerReference CRS ({initial_crs.code})."
        )
    crs = initial_crs or opts.crs
    if crs is not None and crs.srid is None and initial.kind == "catalogLayer":
        raise ValueError(f"A chain on a stored layer needs a CRS with an EPSG code, and {crs.code!r} has none.")
    source_crs = None if initial.kind == "catalogLayer" else crs
    return ChainState(initial=replace(initial, crs=source_crs, output_crs=None), crs=crs, options=opts)


def _resolve_persist_destination(
    destination: LayerDestination | None, layer: str | None, crs: CrsReference | None
) -> LayerDestination:
    if destination is not None and layer is not None:
        raise ValueError("Pass either destination or layer to persist(), not both.")
    if destination is not None:
        return destination
    if layer is not None:
        srid = crs.srid if (crs is not None and crs.srid is not None) else _DEFAULT_TARGET_SRID
        return LayerDestination(layer=layer, target_srid=srid)
    raise ValueError("persist() requires either a LayerDestination or a layer name.")


class _SyncGpRunner(Protocol):
    def _ensure_succeeded(self, terminal: "GeoprocessingJob", opts: ExecutionOptions) -> "GeoprocessingJob": ...
    def _finish(self, job: "GeoprocessingJob", options: ExecutionOptions) -> JsonObject: ...
    def processes(self) -> JsonObject: ...
    def describe(self, process_id: str) -> JsonObject: ...
    def submit_request(
        self, process_id: str, inputs: Mapping[str, Any], options: SubmissionOptions | None = None
    ) -> "GeoprocessingJob": ...
    def wait_for_job(
        self, job: "GeoprocessingJob | str", options: WaitOptions | None = None
    ) -> "GeoprocessingJob": ...
    def results(self, job_id: "str | GeoprocessingJob") -> JsonObject: ...
    def submit_persist_layer(
        self,
        source: LayerReference | ArtifactReference,
        destination: LayerDestination,
        options: SubmissionOptions | None = None,
    ) -> "GeoprocessingJob": ...
    def _layer_srid(self, layer: StorageLayerId) -> int: ...
    def _require_catalog_sink(self) -> None: ...
    def result_committed_sink(self, results: Mapping[str, Any]) -> CommittedSinkReceipt: ...


class _AsyncGpRunner(Protocol):
    def _ensure_succeeded(self, terminal: "GeoprocessingJob", opts: ExecutionOptions) -> "GeoprocessingJob": ...
    async def _finish(self, job: "GeoprocessingJob", options: ExecutionOptions) -> JsonObject: ...
    async def processes(self) -> JsonObject: ...
    async def describe(self, process_id: str) -> JsonObject: ...
    async def submit_request(
        self, process_id: str, inputs: Mapping[str, Any], options: SubmissionOptions | None = None
    ) -> "GeoprocessingJob": ...
    async def wait_for_job(
        self, job: "GeoprocessingJob | str", options: WaitOptions | None = None
    ) -> "GeoprocessingJob": ...
    async def results(self, job_id: "str | GeoprocessingJob") -> JsonObject: ...
    async def submit_persist_layer(
        self,
        source: LayerReference | ArtifactReference,
        destination: LayerDestination,
        options: SubmissionOptions | None = None,
    ) -> "GeoprocessingJob": ...
    async def _layer_srid(self, layer: StorageLayerId) -> int: ...
    async def _require_catalog_sink(self) -> None: ...
    async def result_committed_sink(self, results: Mapping[str, Any]) -> CommittedSinkReceipt: ...


class _BaseGeoprocessingChain(_AnalyticsChainMixin):
    """Shared immutable step builder for sync and async geoprocessing chains."""

    def __init__(self, gp: Any, state: ChainState) -> None:
        self._gp = gp
        self._state = state

    def _program(self, options: Mapping[str, Any]) -> ChainProgram:
        if not self._state.steps:
            raise ValueError(f"{type(self).__name__} has no steps to run.")
        return run_chain(self._gp, self._state, ChainRunConfig.from_options(options))

    def _append(self, step: PlannedStep) -> Self:
        if self._state.steps and self._state.steps[-1].kind == "persist":
            raise ValueError("Cannot add processing steps after persist().")
        next_state = ChainState(
            initial=self._state.initial,
            crs=self._state.crs,
            options=self._state.options,
            steps=(*self._state.steps, step),
        )
        return type(self)(self._gp, next_state)

    def _append_analytics(self, kind: str, call: _FluentCall) -> Self:
        return self._append(PlannedStep(kind, call.process_id, params=call.inputs, execution=call.execution))

    def buffer(self, distance: float, *, unit: str | None = None, options: BufferOptions | None = None) -> Self:
        """Append a typed buffer step (``analytics.buffer-aggregate``)."""
        opts = options or BufferOptions()
        params = buffer_params(distance, unit, opts)
        return self._append(PlannedStep("buffer", BUFFER_PROCESS_ID, params=params, execution=opts.execution))

    def clip(self, clip_layer: OverlayInput, *, options: ExecutionOptions | None = None) -> Self:
        """Append a clip step (``overlay.clip``)."""
        return self._append(
            PlannedStep("clip", CLIP_PROCESS_ID, params={"clip": coerce_overlay_input(clip_layer)}, execution=options)
        )

    def dissolve(
        self, *, fields: Sequence[str] | str | None = None, options: DissolveOptions | None = None
    ) -> Self:
        """Append a dissolve step (``analytics.buffer-aggregate-managed``)."""
        opts = options or DissolveOptions()
        params = dissolve_params(fields, opts)
        return self._append(PlannedStep("dissolve", DISSOLVE_PROCESS_ID, params=params, execution=opts.execution))

    def intersect(self, overlay_layer: OverlayInput, *, options: ExecutionOptions | None = None) -> Self:
        """Append an intersect step (``overlay.intersect``)."""
        params = {"overlay": coerce_overlay_input(overlay_layer)}
        return self._append(PlannedStep("intersect", INTERSECT_PROCESS_ID, params=params, execution=options))

    def union(self, overlay_layer: OverlayInput, *, options: ExecutionOptions | None = None) -> Self:
        """Append a union step (``overlay.union``)."""
        params = {"overlay": coerce_overlay_input(overlay_layer)}
        return self._append(PlannedStep("union", UNION_PROCESS_ID, params=params, execution=options))

    def erase(self, erase_layer: OverlayInput, *, options: ExecutionOptions | None = None) -> Self:
        """Append an erase step (``overlay.erase``)."""
        params = {"erase": coerce_overlay_input(erase_layer)}
        return self._append(PlannedStep("erase", ERASE_PROCESS_ID, params=params, execution=options))

    def step(
        self, process_id: str, inputs: Mapping[str, Any] | None = None, options: ExecutionOptions | None = None
    ) -> Self:
        """Append a custom registered OGC process step to the chain."""
        return self._append(PlannedStep("step", process_id, params=dict(inputs or {}), execution=options))

    def persist(
        self,
        destination: LayerDestination | None = None,
        *,
        layer: str | None = None,
        options: ExecutionOptions | None = None,
    ) -> Self:
        """Append a governed catalog persistence step (``sink.honua-layer``)."""
        dest = _resolve_persist_destination(destination, layer, self._state.crs)
        return self._append(PlannedStep("persist", "sink.honua-layer", destination=dest, execution=options))


class GeoprocessingChain(_BaseGeoprocessingChain):
    """Synchronous fluent builder for multi-step vector geoprocessing chains."""

    _gp: _SyncGpRunner

    def run(self, **options: Unpack[ChainRunOptions]) -> ChainRunResult:
        """Execute every queued step in order and return a :class:`ChainRunResult`.

        A run that reaches its ``timeout`` raises :class:`TimeoutError`, unless the last step finished; then the
        result is returned. The error names the jobs that finished, or it is a :class:`GeoprocessingTimeoutError` with
        the id of the job that was running.
        """
        return drive_sync(self._program(options))


class AsyncGeoprocessingChain(_BaseGeoprocessingChain):
    """Asynchronous fluent builder for multi-step vector geoprocessing chains."""

    _gp: _AsyncGpRunner

    async def run(self, **options: Unpack[ChainRunOptions]) -> ChainRunResult:
        """Execute every queued step in order asynchronously and return :class:`ChainRunResult`.

        A run that reaches its ``timeout`` raises :class:`TimeoutError`, unless the last step finished; then the
        result is returned. The error names the jobs that finished, or it is a :class:`GeoprocessingTimeoutError` with
        the id of the job that was running.
        """
        return await drive_async(self._program(options))
