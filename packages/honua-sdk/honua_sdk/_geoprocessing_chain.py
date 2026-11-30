"""Fluent immutable vector geoprocessing chain builders and coercion helpers."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, Self

from ._geoprocessing_lifecycle import CommittedSinkReceipt, ExecutionOptions, SubmissionOptions, WaitOptions
from ._geoprocessing_models import ArtifactReference, CrsReference, LayerReference, encode_geojson_data_uri
from ._geoprocessing_results import LayerDestination

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .geoprocessing import GeoprocessingJob

JsonObject = dict[str, Any]
LayerInput = LayerReference | int | Mapping[str, Any]
OverlayInput = LayerReference | ArtifactReference | Mapping[str, Any] | str

BUFFER_PROCESS_ID = "analytics.buffer-aggregate"
CLIP_PROCESS_ID = "overlay.clip"
DISSOLVE_PROCESS_ID = "analytics.buffer-aggregate-managed"
INTERSECT_PROCESS_ID = "overlay.intersect"
UNION_PROCESS_ID = "overlay.union"
ERASE_PROCESS_ID = "overlay.erase"
_DEFAULT_TARGET_SRID = 4326


def format_number(value: float, label: str) -> str:
    """Format a finite numeric parameter to the server wire string."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number; got {value!r}.")
    if isinstance(value, int):
        return str(value)
    return str(int(value)) if value.is_integer() else str(value)


def format_fields(fields: Sequence[str] | str | None) -> str | None:
    """Normalize field names to a comma-separated string or ``None``."""
    if fields is None:
        return None
    if isinstance(fields, str):
        cleaned = fields.strip()
        return cleaned or None
    cleaned_items = [str(item).strip() for item in fields if str(item).strip()]
    return ",".join(cleaned_items) if cleaned_items else None


def coerce_layer_input(layer: LayerInput, crs: CrsReference | None = None) -> LayerReference:
    """Coerce a catalog layer id, GeoJSON mapping, GP results dict, or handle to :class:`LayerReference`."""
    if isinstance(layer, LayerReference):
        return layer
    if isinstance(layer, int) and not isinstance(layer, bool):
        return LayerReference.from_catalog_layer(layer, output_crs=crs)
    if isinstance(layer, Mapping):
        if layer.get("type") == "FeatureCollection":
            return LayerReference.from_geojson(layer, crs=crs)
        return LayerReference.from_result(layer, crs=crs)
    raise TypeError(
        "input_layer must be a LayerReference, catalog layer int, GeoJSON FeatureCollection, or GP results mapping."
    )


def coerce_overlay_input(overlay: OverlayInput) -> str:
    """Encode an overlay layer input as a data URI or artifact reference string."""
    if isinstance(overlay, str):
        if not overlay.strip():
            raise ValueError("Overlay input string must not be blank.")
        return overlay
    if isinstance(overlay, ArtifactReference):
        return overlay.to_input_value()
    if isinstance(overlay, LayerReference):
        if overlay.kind == "inlineGeoJson" and overlay.inline_geojson is not None:
            return encode_geojson_data_uri(overlay.inline_geojson)
        if overlay.kind == "artifactRef" and overlay.artifact_ref is not None:
            return overlay.artifact_ref.to_input_value()
        raise ValueError("Overlay LayerReference must be an inlineGeoJson or artifactRef handle.")
    if isinstance(overlay, Mapping):
        if overlay.get("type") == "FeatureCollection":
            return encode_geojson_data_uri(overlay)
        return ArtifactReference.from_results(overlay).to_input_value()
    raise TypeError(
        "Overlay input must be a FeatureCollection, LayerReference, ArtifactReference, results dict, or URI."
    )


@dataclass(frozen=True)
class BufferOptions:
    """Typed options for vector buffer operations."""

    unit: str = "meters"
    dissolve: bool = False
    group_by_fields: Sequence[str] | None = None
    execution: ExecutionOptions | None = None


@dataclass(frozen=True)
class DissolveOptions:
    """Typed options for vector dissolve operations."""

    unit: str = "meters"
    execution: ExecutionOptions | None = None


@dataclass(frozen=True)
class ChainOptions:
    """Default CRS, wait, execution, and idempotency settings for a GP chain."""

    crs: CrsReference | None = None
    wait: WaitOptions = field(default_factory=WaitOptions)
    idempotency_prefix: str | None = None
    execution: ExecutionOptions | None = None


@dataclass(frozen=True)
class ChainStepResult:
    """Outcome of one executed step in a geoprocessing chain."""

    process_id: str
    job: "GeoprocessingJob"
    results: JsonObject


@dataclass(frozen=True)
class ChainRunResult:
    """Structured outcome returned by :meth:`GeoprocessingChain.run`."""

    steps: tuple[ChainStepResult, ...]
    results: JsonObject
    sink_receipt: CommittedSinkReceipt | None = None

    @property
    def last_job(self) -> "GeoprocessingJob":
        """Terminal job metadata for the final step executed in the chain."""
        return self.steps[-1].job

    @property
    def job_ids(self) -> tuple[str, ...]:
        """Ordered durable job identifiers across all executed chain steps."""
        return tuple(step.job.job_id for step in self.steps)


@dataclass(frozen=True)
class _PlannedStep:
    kind: str
    process_id: str
    params: Mapping[str, Any] = field(default_factory=dict)
    destination: LayerDestination | None = None
    execution: ExecutionOptions | None = None


@dataclass(frozen=True)
class _ChainState:
    initial: LayerReference
    crs: CrsReference | None
    options: ChainOptions
    steps: tuple[_PlannedStep, ...] = ()


def initial_chain_state(input_layer: LayerInput, options: ChainOptions | None) -> _ChainState:
    """Resolve the initial immutable state for a new geoprocessing chain."""
    opts = options or ChainOptions()
    initial = coerce_layer_input(input_layer, crs=opts.crs)
    resolved_crs = opts.crs or initial.output_crs or initial.crs
    return _ChainState(initial=initial, crs=resolved_crs, options=opts)


def _resolve_step_execution(step: _PlannedStep, chain_opts: ChainOptions, step_index: int) -> ExecutionOptions:
    base = step.execution or chain_opts.execution or ExecutionOptions(wait=chain_opts.wait)
    if base.submission.idempotency_key is not None or not chain_opts.idempotency_prefix:
        return base
    sub = SubmissionOptions(
        response_mode=base.submission.response_mode,
        respond_async=base.submission.respond_async,
        outputs=base.submission.outputs,
        idempotency_key=f"{chain_opts.idempotency_prefix}-{step_index}-{step.kind}",
    )
    return ExecutionOptions(submission=sub, wait=base.wait, raise_on_failure=base.raise_on_failure)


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


def _step_inputs_for_layer(layer: LayerReference, step: _PlannedStep) -> JsonObject:
    inputs = layer.to_inputs()
    inputs.update(step.params)
    return inputs


class _SyncGpRunner(Protocol):
    def _ensure_succeeded(self, terminal: "GeoprocessingJob", opts: ExecutionOptions) -> "GeoprocessingJob": ...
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
    def result_committed_sink(self, results: Mapping[str, Any]) -> CommittedSinkReceipt: ...


class _AsyncGpRunner(Protocol):
    def _ensure_succeeded(self, terminal: "GeoprocessingJob", opts: ExecutionOptions) -> "GeoprocessingJob": ...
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
    async def result_committed_sink(self, results: Mapping[str, Any]) -> CommittedSinkReceipt: ...


class _BaseGeoprocessingChain:
    """Shared immutable step builder for sync and async geoprocessing chains."""

    def __init__(self, gp: Any, state: _ChainState) -> None:
        self._gp = gp
        self._state = state

    def _append(self, step: _PlannedStep) -> Self:
        if self._state.steps and self._state.steps[-1].kind == "persist":
            raise ValueError("Cannot add processing steps after persist().")
        next_state = _ChainState(
            initial=self._state.initial,
            crs=self._state.crs,
            options=self._state.options,
            steps=(*self._state.steps, step),
        )
        return type(self)(self._gp, next_state)

    def buffer(self, distance: float, *, unit: str | None = None, options: BufferOptions | None = None) -> Self:
        """Append a typed buffer step (``analytics.buffer-aggregate``)."""
        opts = options or BufferOptions()
        params: JsonObject = {
            "distance": format_number(distance, "distance"),
            "unit": unit if unit is not None else opts.unit,
            "dissolve": "true" if opts.dissolve else "false",
        }
        group_by = format_fields(opts.group_by_fields)
        if group_by is not None:
            params["groupByFields"] = group_by
        return self._append(_PlannedStep("buffer", BUFFER_PROCESS_ID, params=params, execution=opts.execution))

    def clip(self, clip_layer: OverlayInput, *, options: ExecutionOptions | None = None) -> Self:
        """Append a clip step (``overlay.clip``)."""
        return self._append(
            _PlannedStep("clip", CLIP_PROCESS_ID, params={"clip": coerce_overlay_input(clip_layer)}, execution=options)
        )

    def dissolve(
        self, *, fields: Sequence[str] | str | None = None, options: DissolveOptions | None = None
    ) -> Self:
        """Append a dissolve step (``analytics.buffer-aggregate-managed``)."""
        opts = options or DissolveOptions()
        params: JsonObject = {"distance": "0", "unit": opts.unit, "dissolve": "true"}
        group_by = format_fields(fields)
        if group_by is not None:
            params["groupByFields"] = group_by
        return self._append(_PlannedStep("dissolve", DISSOLVE_PROCESS_ID, params=params, execution=opts.execution))

    def intersect(self, overlay_layer: OverlayInput, *, options: ExecutionOptions | None = None) -> Self:
        """Append an intersect step (``overlay.intersect``)."""
        params = {"overlay": coerce_overlay_input(overlay_layer)}
        return self._append(_PlannedStep("intersect", INTERSECT_PROCESS_ID, params=params, execution=options))

    def union(self, overlay_layer: OverlayInput, *, options: ExecutionOptions | None = None) -> Self:
        """Append a union step (``overlay.union``)."""
        params = {"overlay": coerce_overlay_input(overlay_layer)}
        return self._append(_PlannedStep("union", UNION_PROCESS_ID, params=params, execution=options))

    def erase(self, erase_layer: OverlayInput, *, options: ExecutionOptions | None = None) -> Self:
        """Append an erase step (``overlay.erase``)."""
        params = {"erase": coerce_overlay_input(erase_layer)}
        return self._append(_PlannedStep("erase", ERASE_PROCESS_ID, params=params, execution=options))

    def step(
        self, process_id: str, inputs: Mapping[str, Any] | None = None, options: ExecutionOptions | None = None
    ) -> Self:
        """Append a custom registered OGC process step to the chain."""
        return self._append(_PlannedStep("step", process_id, params=dict(inputs or {}), execution=options))

    def persist(
        self,
        destination: LayerDestination | None = None,
        *,
        layer: str | None = None,
        options: ExecutionOptions | None = None,
    ) -> Self:
        """Append a governed catalog persistence step (``sink.honua-layer``)."""
        dest = _resolve_persist_destination(destination, layer, self._state.crs)
        return self._append(_PlannedStep("persist", "sink.honua-layer", destination=dest, execution=options))


class GeoprocessingChain(_BaseGeoprocessingChain):
    """Synchronous fluent builder for multi-step vector geoprocessing chains."""

    _gp: _SyncGpRunner

    def _run_step(
        self, layer: LayerReference, step: _PlannedStep, exec_opts: ExecutionOptions
    ) -> tuple[ChainStepResult, LayerReference, CommittedSinkReceipt | None]:
        if step.kind == "persist" and step.destination is not None:
            job = self._gp.submit_persist_layer(layer, step.destination, exec_opts.submission)
            terminal = self._gp._ensure_succeeded(self._gp.wait_for_job(job, exec_opts.wait), exec_opts)
            step_results = self._gp.results(terminal)
            return ChainStepResult(step.process_id, terminal, step_results), layer, self._gp.result_committed_sink(
                step_results
            )
        job = self._gp.submit_request(step.process_id, _step_inputs_for_layer(layer, step), exec_opts.submission)
        terminal = self._gp._ensure_succeeded(self._gp.wait_for_job(job, exec_opts.wait), exec_opts)
        step_results = self._gp.results(terminal)
        next_layer = LayerReference.from_result(step_results, crs=self._state.crs)
        return ChainStepResult(step.process_id, terminal, step_results), next_layer, None

    def run(self) -> ChainRunResult:
        """Execute every queued step in order and return a :class:`ChainRunResult`."""
        if not self._state.steps:
            raise ValueError("GeoprocessingChain has no steps to run.")
        layer, completed, receipt = self._state.initial, [], None
        for index, step in enumerate(self._state.steps, start=1):
            step_result, layer, step_receipt = self._run_step(
                layer, step, _resolve_step_execution(step, self._state.options, index)
            )
            completed.append(step_result)
            if step_receipt is not None:
                receipt = step_receipt
        return ChainRunResult(steps=tuple(completed), results=completed[-1].results, sink_receipt=receipt)


class AsyncGeoprocessingChain(_BaseGeoprocessingChain):
    """Asynchronous fluent builder for multi-step vector geoprocessing chains."""

    _gp: _AsyncGpRunner

    async def _run_step(
        self, layer: LayerReference, step: _PlannedStep, exec_opts: ExecutionOptions
    ) -> tuple[ChainStepResult, LayerReference, CommittedSinkReceipt | None]:
        if step.kind == "persist" and step.destination is not None:
            job = await self._gp.submit_persist_layer(layer, step.destination, exec_opts.submission)
            terminal = self._gp._ensure_succeeded(await self._gp.wait_for_job(job, exec_opts.wait), exec_opts)
            step_results = await self._gp.results(terminal)
            receipt = await self._gp.result_committed_sink(step_results)
            return ChainStepResult(step.process_id, terminal, step_results), layer, receipt
        job = await self._gp.submit_request(step.process_id, _step_inputs_for_layer(layer, step), exec_opts.submission)
        terminal = self._gp._ensure_succeeded(await self._gp.wait_for_job(job, exec_opts.wait), exec_opts)
        step_results = await self._gp.results(terminal)
        next_layer = LayerReference.from_result(step_results, crs=self._state.crs)
        return ChainStepResult(step.process_id, terminal, step_results), next_layer, None

    async def run(self) -> ChainRunResult:
        """Execute every queued step in order asynchronously and return :class:`ChainRunResult`."""
        if not self._state.steps:
            raise ValueError("AsyncGeoprocessingChain has no steps to run.")
        layer, completed, receipt = self._state.initial, [], None
        for index, step in enumerate(self._state.steps, start=1):
            step_result, layer, step_receipt = await self._run_step(
                layer, step, _resolve_step_execution(step, self._state.options, index)
            )
            completed.append(step_result)
            if step_receipt is not None:
                receipt = step_receipt
        return ChainRunResult(steps=tuple(completed), results=completed[-1].results, sink_receipt=receipt)
