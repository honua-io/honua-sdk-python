"""Fluent immutable vector geoprocessing chain builders."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol, Self, TypedDict, Unpack

from ._geoprocessing_analytics_fluent import _AnalyticsChainMixin, _FluentCall, resolve_analytics_chain_step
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

    def _append_analytics(self, kind: str, call: _FluentCall) -> Self:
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


class ChainRunOptions(TypedDict, total=False):
    """Optional execution controls accepted by :meth:`GeoprocessingChain.run`."""

    timeout: float | None
    dismiss_on_cancel: bool


@dataclass(frozen=True)
class _ChainRunConfig:
    deadline: float | None
    dismiss_on_cancel: bool = False


@dataclass(frozen=True)
class _StepRun:
    layer: LayerReference
    step: _PlannedStep
    exec_opts: ExecutionOptions
    config: _ChainRunConfig


def _parse_run_config(options: Mapping[str, Any]) -> _ChainRunConfig:
    unexpected = sorted(set(options) - {"timeout", "dismiss_on_cancel"})
    if unexpected:
        raise TypeError(f"run() got an unexpected keyword argument {unexpected[0]!r}")
    timeout = options.get("timeout")
    if timeout is None:
        deadline = None
    elif isinstance(timeout, bool) or timeout <= 0:
        raise ValueError("timeout must be a positive number of seconds.")
    else:
        deadline = time.monotonic() + float(timeout)
    return _ChainRunConfig(deadline=deadline, dismiss_on_cancel=bool(options.get("dismiss_on_cancel", False)))


def _check_deadline(deadline: float | None) -> float | None:
    if deadline is None:
        return None
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Geoprocessing chain exceeded timeout.")
    return remaining


def _budgeted_execution(exec_opts: ExecutionOptions, config: _ChainRunConfig) -> ExecutionOptions:
    base_wait = exec_opts.wait
    step_timeout = base_wait.timeout
    remaining = _check_deadline(config.deadline)
    if remaining is not None:
        step_timeout = remaining if step_timeout is None else min(step_timeout, remaining)
    wait = replace(
        base_wait,
        timeout=step_timeout,
        dismiss_on_timeout=base_wait.dismiss_on_timeout or config.dismiss_on_cancel,
    )
    return replace(exec_opts, wait=wait)


def _best_effort_dismiss_sync(gp: Any, job_id: str) -> None:
    safe_fn = getattr(gp, "_safe_dismiss", None)
    if callable(safe_fn):
        with contextlib.suppress(Exception):
            safe_fn(job_id)
        return
    dismiss_fn = getattr(gp, "dismiss", None)
    if callable(dismiss_fn):
        with contextlib.suppress(Exception):
            dismiss_fn(job_id)


async def _best_effort_dismiss_async(gp: Any, job_id: str) -> None:
    safe_fn = getattr(gp, "_safe_dismiss", None)
    if callable(safe_fn):
        with contextlib.suppress(Exception):
            await asyncio.shield(safe_fn(job_id))
        return
    dismiss_fn = getattr(gp, "dismiss", None)
    if callable(dismiss_fn):
        with contextlib.suppress(Exception):
            await asyncio.shield(dismiss_fn(job_id))


class GeoprocessingChain(_BaseGeoprocessingChain):
    """Synchronous fluent builder for multi-step vector geoprocessing chains."""

    _gp: _SyncGpRunner

    def _submit_step(self, ctx: _StepRun) -> tuple[str, "GeoprocessingJob"]:
        if ctx.step.kind == "persist" and ctx.step.destination is not None:
            job = self._gp.submit_persist_layer(ctx.layer, ctx.step.destination, ctx.exec_opts.submission)
            return ctx.step.process_id, job
        process_id, inputs = _resolve_chain_step(ctx.layer, ctx.step)
        return process_id, self._gp.submit_request(process_id, inputs, ctx.exec_opts.submission)

    def _run_step(self, ctx: _StepRun) -> tuple[ChainStepResult, CommittedSinkReceipt | None]:
        _check_deadline(ctx.config.deadline)
        process_id, job = self._submit_step(ctx)
        try:
            wait_opts = _budgeted_execution(ctx.exec_opts, ctx.config)
            terminal = self._gp._ensure_succeeded(self._gp.wait_for_job(job, wait_opts.wait), wait_opts)
        except KeyboardInterrupt:
            if ctx.config.dismiss_on_cancel:
                _best_effort_dismiss_sync(self._gp, job.job_id)
            raise
        except TimeoutError:
            if ctx.config.dismiss_on_cancel:
                _best_effort_dismiss_sync(self._gp, job.job_id)
            raise
        _check_deadline(ctx.config.deadline)
        step_results = self._gp.results(terminal)
        receipt = (
            self._gp.result_committed_sink(step_results)
            if ctx.step.kind == "persist" and ctx.step.destination is not None
            else None
        )
        return ChainStepResult(process_id, terminal, step_results), receipt

    def run(self, **options: Unpack[ChainRunOptions]) -> ChainRunResult:
        """Execute every queued step in order and return a :class:`ChainRunResult`."""
        if not self._state.steps:
            raise ValueError("GeoprocessingChain has no steps to run.")
        config = _parse_run_config(options)
        layer, completed, receipt = self._state.initial, [], None
        total_steps = len(self._state.steps)
        for index, step in enumerate(self._state.steps, start=1):
            base_opts = _resolve_step_execution(step, self._state.options, index)
            step_result, step_receipt = self._run_step(_StepRun(layer, step, base_opts, config))
            completed.append(step_result)
            if step_receipt is not None:
                receipt = step_receipt
            elif index < total_steps:
                layer = LayerReference.from_result(step_result.results, crs=self._state.crs)
        _check_deadline(config.deadline)
        return ChainRunResult(steps=tuple(completed), results=completed[-1].results, sink_receipt=receipt)


class AsyncGeoprocessingChain(_BaseGeoprocessingChain):
    """Asynchronous fluent builder for multi-step vector geoprocessing chains."""

    _gp: _AsyncGpRunner

    async def _submit_step(self, ctx: _StepRun) -> tuple[str, "GeoprocessingJob"]:
        if ctx.step.kind == "persist" and ctx.step.destination is not None:
            job = await self._gp.submit_persist_layer(ctx.layer, ctx.step.destination, ctx.exec_opts.submission)
            return ctx.step.process_id, job
        process_id, inputs = _resolve_chain_step(ctx.layer, ctx.step)
        return process_id, await self._gp.submit_request(process_id, inputs, ctx.exec_opts.submission)

    async def _run_step(self, ctx: _StepRun) -> tuple[ChainStepResult, CommittedSinkReceipt | None]:
        _check_deadline(ctx.config.deadline)
        process_id, job = await self._submit_step(ctx)
        try:
            wait_opts = _budgeted_execution(ctx.exec_opts, ctx.config)
            waited = await self._gp.wait_for_job(job, wait_opts.wait)
            terminal = self._gp._ensure_succeeded(waited, wait_opts)
        except asyncio.CancelledError:
            if ctx.config.dismiss_on_cancel:
                await _best_effort_dismiss_async(self._gp, job.job_id)
            raise
        except TimeoutError:
            if ctx.config.dismiss_on_cancel:
                await _best_effort_dismiss_async(self._gp, job.job_id)
            raise
        _check_deadline(ctx.config.deadline)
        step_results = await self._gp.results(terminal)
        receipt = (
            await self._gp.result_committed_sink(step_results)
            if ctx.step.kind == "persist" and ctx.step.destination is not None
            else None
        )
        return ChainStepResult(process_id, terminal, step_results), receipt

    async def run(self, **options: Unpack[ChainRunOptions]) -> ChainRunResult:
        """Execute every queued step in order asynchronously and return :class:`ChainRunResult`."""
        if not self._state.steps:
            raise ValueError("AsyncGeoprocessingChain has no steps to run.")
        config = _parse_run_config(options)
        layer, completed, receipt = self._state.initial, [], None
        total_steps = len(self._state.steps)
        for index, step in enumerate(self._state.steps, start=1):
            base_opts = _resolve_step_execution(step, self._state.options, index)
            step_result, step_receipt = await self._run_step(_StepRun(layer, step, base_opts, config))
            completed.append(step_result)
            if step_receipt is not None:
                receipt = step_receipt
            elif index < total_steps:
                layer = LayerReference.from_result(step_result.results, crs=self._state.crs)
        _check_deadline(config.deadline)
        return ChainRunResult(steps=tuple(completed), results=completed[-1].results, sink_receipt=receipt)
