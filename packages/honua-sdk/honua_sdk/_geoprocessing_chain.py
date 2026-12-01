"""Fluent immutable vector geoprocessing chain builders."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, Self

from ._geoprocessing_analytics_fluent import _AnalyticsCall, _AnalyticsChainMixin, resolve_analytics_chain_step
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
    build_overlay_primary_inputs,
    coerce_layer_input,
    coerce_overlay_input,
    dissolve_params,
    resolve_buffer_for_layer,
    resolve_dissolve_for_layer,
)
from ._geoprocessing_lifecycle import CommittedSinkReceipt, ExecutionOptions, SubmissionOptions, WaitOptions
from ._geoprocessing_models import ArtifactReference, CrsReference, LayerReference
from ._geoprocessing_results import LayerDestination

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .geoprocessing import GeoprocessingJob

_DEFAULT_TARGET_SRID = 4326


@dataclass(frozen=True)
class ChainOptions:
    """Default CRS, wait, execution, and idempotency settings for a GP chain."""

    crs: CrsReference | None = None
    wait: WaitOptions = field(default_factory=WaitOptions)
    idempotency_prefix: str | None = None
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        if (
            self.idempotency_prefix is not None
            and self.execution is not None
            and self.execution.submission.idempotency_key is not None
        ):
            raise ValueError(
                "Supply either ChainOptions.idempotency_prefix or ChainOptions.execution.submission.idempotency_key, "
                "not both."
            )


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
    initial_crs = initial.output_crs or initial.crs
    if opts.crs is not None and initial_crs is not None and opts.crs != initial_crs:
        raise ValueError(
            f"ChainOptions.crs ({opts.crs.code}) conflicts with input LayerReference CRS ({initial_crs.code})."
        )
    return _ChainState(initial=initial, crs=initial_crs or opts.crs, options=opts)


def _resolve_step_execution(step: _PlannedStep, chain_opts: ChainOptions, step_index: int) -> ExecutionOptions:
    if step.execution is not None:
        base = step.execution
        if base.submission.idempotency_key is not None:
            return base
        prefix = chain_opts.idempotency_prefix or (
            chain_opts.execution.submission.idempotency_key if chain_opts.execution is not None else None
        )
    else:
        base = chain_opts.execution or ExecutionOptions(wait=chain_opts.wait)
        prefix = chain_opts.idempotency_prefix or base.submission.idempotency_key
    if not prefix:
        return base
    sub = SubmissionOptions(
        response_mode=base.submission.response_mode,
        respond_async=base.submission.respond_async,
        outputs=base.submission.outputs,
        idempotency_key=f"{prefix}-{step_index}-{step.kind}",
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


_OVERLAY_STEP_KINDS = frozenset({"clip", "intersect", "union", "erase"})


def _resolve_chain_step(layer: LayerReference, step: _PlannedStep) -> tuple[str, JsonObject]:
    analytics = resolve_analytics_chain_step(layer, step)
    if analytics is not None:
        return analytics
    if step.kind == "buffer":
        return resolve_buffer_for_layer(layer, step.params)
    if step.kind == "dissolve":
        return resolve_dissolve_for_layer(layer, step.params)
    if step.kind in _OVERLAY_STEP_KINDS:
        inputs = build_overlay_primary_inputs(layer, process_id=step.process_id)
        inputs.update(step.params)
        return step.process_id, inputs
    inputs = layer.to_inputs()
    inputs.update(step.params)
    return step.process_id, inputs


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


class _BaseGeoprocessingChain(_AnalyticsChainMixin):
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

    def _append_analytics(self, kind: str, call: _AnalyticsCall) -> Self:
        return self._append(_PlannedStep(kind, call.process_id, params=call.inputs, execution=call.execution))

    def buffer(self, distance: float, *, unit: str | None = None, options: BufferOptions | None = None) -> Self:
        """Append a typed buffer step (``analytics.buffer-aggregate``)."""
        opts = options or BufferOptions()
        params = buffer_params(distance, unit, opts)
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
        params = dissolve_params(fields, opts)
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
    ) -> tuple[ChainStepResult, CommittedSinkReceipt | None]:
        if step.kind == "persist" and step.destination is not None:
            job = self._gp.submit_persist_layer(layer, step.destination, exec_opts.submission)
            terminal = self._gp._ensure_succeeded(self._gp.wait_for_job(job, exec_opts.wait), exec_opts)
            step_results = self._gp.results(terminal)
            return ChainStepResult(step.process_id, terminal, step_results), self._gp.result_committed_sink(
                step_results
            )
        process_id, inputs = _resolve_chain_step(layer, step)
        job = self._gp.submit_request(process_id, inputs, exec_opts.submission)
        terminal = self._gp._ensure_succeeded(self._gp.wait_for_job(job, exec_opts.wait), exec_opts)
        step_results = self._gp.results(terminal)
        return ChainStepResult(process_id, terminal, step_results), None

    def run(self) -> ChainRunResult:
        """Execute every queued step in order and return a :class:`ChainRunResult`."""
        if not self._state.steps:
            raise ValueError("GeoprocessingChain has no steps to run.")
        layer, completed, receipt = self._state.initial, [], None
        total_steps = len(self._state.steps)
        for index, step in enumerate(self._state.steps, start=1):
            step_result, step_receipt = self._run_step(
                layer, step, _resolve_step_execution(step, self._state.options, index)
            )
            completed.append(step_result)
            if step_receipt is not None:
                receipt = step_receipt
            elif index < total_steps:
                layer = LayerReference.from_result(step_result.results, crs=self._state.crs)
        return ChainRunResult(steps=tuple(completed), results=completed[-1].results, sink_receipt=receipt)


class AsyncGeoprocessingChain(_BaseGeoprocessingChain):
    """Asynchronous fluent builder for multi-step vector geoprocessing chains."""

    _gp: _AsyncGpRunner

    async def _run_step(
        self, layer: LayerReference, step: _PlannedStep, exec_opts: ExecutionOptions
    ) -> tuple[ChainStepResult, CommittedSinkReceipt | None]:
        if step.kind == "persist" and step.destination is not None:
            job = await self._gp.submit_persist_layer(layer, step.destination, exec_opts.submission)
            terminal = self._gp._ensure_succeeded(await self._gp.wait_for_job(job, exec_opts.wait), exec_opts)
            step_results = await self._gp.results(terminal)
            receipt = await self._gp.result_committed_sink(step_results)
            return ChainStepResult(step.process_id, terminal, step_results), receipt
        process_id, inputs = _resolve_chain_step(layer, step)
        job = await self._gp.submit_request(process_id, inputs, exec_opts.submission)
        terminal = self._gp._ensure_succeeded(await self._gp.wait_for_job(job, exec_opts.wait), exec_opts)
        step_results = await self._gp.results(terminal)
        return ChainStepResult(process_id, terminal, step_results), None

    async def run(self) -> ChainRunResult:
        """Execute every queued step in order asynchronously and return :class:`ChainRunResult`."""
        if not self._state.steps:
            raise ValueError("AsyncGeoprocessingChain has no steps to run.")
        layer, completed, receipt = self._state.initial, [], None
        total_steps = len(self._state.steps)
        for index, step in enumerate(self._state.steps, start=1):
            step_result, step_receipt = await self._run_step(
                layer, step, _resolve_step_execution(step, self._state.options, index)
            )
            completed.append(step_result)
            if step_receipt is not None:
                receipt = step_receipt
            elif index < total_steps:
                layer = LayerReference.from_result(step_result.results, crs=self._state.crs)
        return ChainRunResult(steps=tuple(completed), results=completed[-1].results, sink_receipt=receipt)
