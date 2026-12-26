"""Run the queued steps of a geoprocessing chain, on a synchronous or an asynchronous client."""

from __future__ import annotations

import math
import time
from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, TypedDict, cast

from ._feature_crs import declared_srid
from ._geoprocessing_analytics_fluent import resolve_analytics_chain_step
from ._geoprocessing_inputs import (
    build_overlay_primary_inputs,
    resolve_buffer_for_layer,
    resolve_dissolve_for_layer,
)
from ._geoprocessing_lifecycle import CommittedSinkReceipt, ExecutionOptions, WaitOptions
from ._geoprocessing_models import CrsReference, JsonObject, LayerReference
from ._geoprocessing_requests import _layer_inputs, labelled_results, requested_output_srid
from ._geoprocessing_results import (
    LayerDestination,
    _feature_collection_from_output,
    _fetchable_output_href,
)
from ._masked_printing import print_without_credentials
from .errors import HonuaError

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .geoprocessing import GeoprocessingJob

REPROJECT_PROCESS_ID = "transform.reproject"


@dataclass(frozen=True)
class ChainOptions:
    """Default CRS, wait, execution, and idempotency settings for a GP chain.

    ``crs`` is the coordinate system that inline features are in. For a catalog layer it is the one the
    chain works in: the chain reprojects the first result to it when the layer uses another one. A server without its
    native worker reprojects between EPSG:4326 and EPSG:3857 only, and keeps any other reprojection queued.
    """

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


@print_without_credentials
@dataclass(frozen=True)
class PlannedStep:
    """One queued step of a chain."""

    kind: str
    process_id: str
    params: Mapping[str, Any] = field(default_factory=dict)
    destination: LayerDestination | None = None
    execution: ExecutionOptions | None = None


@print_without_credentials
@dataclass(frozen=True)
class ChainStepResult:
    """Outcome of one executed step in a geoprocessing chain."""

    process_id: str
    job: "GeoprocessingJob"
    results: JsonObject


@print_without_credentials
@dataclass(frozen=True)
class ChainRunResult:
    """Structured outcome returned by :meth:`honua_sdk.geoprocessing.GeoprocessingChain.run`.

    A chain that may not raise on failure ends with the first job that failed, which has no results.
    """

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
class ChainState:
    """Everything a chain has been told to do."""

    initial: LayerReference
    crs: CrsReference | None
    options: ChainOptions
    steps: tuple[PlannedStep, ...] = ()


class ChainRunOptions(TypedDict, total=False):
    """Optional execution controls accepted by :meth:`GeoprocessingChain.run`.

    ``timeout`` bounds the whole run. ``dismiss_on_cancel`` says whether an interrupted run also cancels the job it
    was waiting for. Without it, the wait options of each step decide on the async client, and the sync client leaves
    the job running.
    """

    timeout: float | None
    dismiss_on_cancel: bool | None


@dataclass(frozen=True)
class ChainRunConfig:
    """The deadline and cancellation choice of one run."""

    deadline: float | None
    dismiss_on_cancel: bool | None = None

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> ChainRunConfig:
        """Validate the keyword arguments of ``run()`` and start its clock."""
        unexpected = sorted(set(options) - set(ChainRunOptions.__annotations__))
        if unexpected:
            raise TypeError(f"run() got an unexpected keyword argument {unexpected[0]!r}")
        timeout = options.get("timeout")
        if timeout is not None and (isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("timeout must be a positive number of seconds.")
        deadline = None if timeout is None else time.monotonic() + float(timeout)
        return cls(deadline=deadline, dismiss_on_cancel=options.get("dismiss_on_cancel"))

    def require_time_for(self, process_id: str, finished: Sequence[_StepOutcome]) -> None:
        """Refuse to start a step after the deadline, and name the jobs whose results the server still has."""
        if self.deadline is not None and time.monotonic() >= self.deadline:
            job_ids = ", ".join(outcome.result.job.job_id for outcome in finished) or "none"
            raise TimeoutError(
                f"Geoprocessing chain exceeded timeout before it submitted {process_id}. Finished jobs: {job_ids}."
            )

    def wait_options(self, base: WaitOptions) -> WaitOptions:
        """Apply this run's deadline and cancellation choice to the wait for a submitted job."""
        limits = [base.timeout] if base.timeout is not None else []
        if self.deadline is not None:
            limits.append(max(0.0, self.deadline - time.monotonic()))
        cancels = base.dismiss_on_cancel if self.dismiss_on_cancel is None else self.dismiss_on_cancel
        return replace(
            base,
            timeout=min(limits, default=None),
            dismiss_on_timeout=base.dismiss_on_timeout or bool(self.dismiss_on_cancel),
            dismiss_on_cancel=cancels,
        )


def resolve_step_execution(step: PlannedStep, chain_opts: ChainOptions, step_index: int) -> ExecutionOptions:
    """Combine the options of a chain and of one of its steps, with the step's own idempotency key."""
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
    submission = replace(base.submission, idempotency_key=f"{prefix}-{step_index}-{step.kind}")
    return replace(base, submission=submission)


def result_layer(outcome: _StepOutcome, chain_crs: CrsReference | None) -> LayerReference:
    """The features of a finished step, as the input of the next one, in *chain_crs* when they have no geometry."""
    results = outcome.result.results
    collection = _feature_collection_from_output(results)
    if collection is not None and not _has_geometry(collection) and declared_srid(collection) is None:
        return LayerReference.from_geojson(collection, crs=chain_crs)
    return LayerReference.from_result(results)


def _has_geometry(collection: Mapping[str, Any]) -> bool:
    return any(feature.get("geometry") for feature in collection["features"])


def _returned_srid(result: ChainStepResult) -> int | None:
    """The coordinate system of the returned features, or ``None`` when no geometry needs reprojecting."""
    collection = _feature_collection_from_output(result.results)
    if collection is None or not _has_geometry(collection):
        return None
    srid = declared_srid(collection)
    if srid is None:
        raise HonuaError(
            f"The server did not say which coordinate system the results of job {result.job.job_id} are in."
        )
    return srid


_OVERLAY_STEP_KINDS = frozenset({"clip", "intersect", "union", "erase"})


def _resolve_chain_step(layer: LayerReference, step: PlannedStep) -> tuple[str, JsonObject]:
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
    return step.process_id, _layer_inputs(step.process_id, layer, step.params)


@print_without_credentials
@dataclass(frozen=True)
class _StepOutcome:
    result: ChainStepResult
    inputs: Mapping[str, Any]
    receipt: CommittedSinkReceipt | None = None


#: The calls that a chain makes on its client, each answered with what the call returned.
ChainProgram = Generator[Any, Any, ChainRunResult]


def run_chain(gp: Any, state: ChainState, config: ChainRunConfig) -> ChainProgram:
    """Run every step of *state* on the sync or async client *gp*, with a driver that answers its calls."""
    return _ChainRunner(gp, state, config).run()


@dataclass(frozen=True)
class _ChainRunner:
    gp: Any
    state: ChainState
    config: ChainRunConfig

    def run(self) -> ChainProgram:
        if any(step.destination is not None for step in self.state.steps):
            yield self.gp._require_catalog_sink()
        layer = self.state.initial
        outcomes: list[_StepOutcome] = []
        for index, step in enumerate(self.state.steps, start=1):
            if outcomes:
                layer = result_layer(outcomes[-1], self.state.crs)
            self.config.require_time_for(step.process_id, outcomes)
            outcomes.append((yield from self._run_step(layer, step, index)))
            if not outcomes[-1].result.job.succeeded:
                break
            reprojection = (yield from self._reprojection(outcomes[-1])) if index == 1 else None
            if reprojection is not None:
                self.config.require_time_for(reprojection.process_id, outcomes)
                layer = result_layer(outcomes[-1], self.state.crs)
                outcomes.append((yield from self._run_step(layer, reprojection, index)))
                if not outcomes[-1].result.job.succeeded:
                    break
        last = outcomes[-1]
        return ChainRunResult(tuple(item.result for item in outcomes), last.result.results, last.receipt)

    def _run_step(self, layer: LayerReference, step: PlannedStep, index: int) -> Generator[Any, Any, _StepOutcome]:
        execution = resolve_step_execution(step, self.state.options, index)
        process_id: str = step.process_id
        inputs: JsonObject = {}
        if step.destination is not None:
            job = yield self.gp.submit_persist_layer(layer, step.destination, execution.submission)
        else:
            process_id, inputs = _resolve_chain_step(layer, step)
            job = yield self.gp.submit_request(process_id, inputs, execution.submission)
        terminal = yield from self._wait(job, execution)
        results = (yield self.gp._results_of(terminal)) if terminal.succeeded else {}
        is_committed = terminal.succeeded and step.destination is not None
        receipt = (yield self.gp._receipt_of(terminal, results)) if is_committed else None
        answer = labelled_results(process_id, inputs, results)
        return _StepOutcome(ChainStepResult(process_id, terminal, answer), inputs, receipt)

    def _wait(self, job: GeoprocessingJob, execution: ExecutionOptions) -> Generator[Any, Any, GeoprocessingJob]:
        try:
            waited = yield self.gp.wait_for_job(job, self.config.wait_options(execution.wait))
        except KeyboardInterrupt:
            if self.config.dismiss_on_cancel:
                yield self.gp._safe_dismiss(job.job_id)
            raise
        return cast("GeoprocessingJob", self.gp._ensure_succeeded(waited, execution))

    def _reprojection(self, first: _StepOutcome) -> Generator[Any, Any, PlannedStep | None]:
        """The step that brings the first result of a catalog layer into the coordinate system of the chain."""
        target, stored = self.state.crs, self.state.initial.storage_layer_id
        if target is None or stored is None:
            return None
        if _fetchable_output_href(first.result.results) is not None:
            source = requested_output_srid(first.inputs) or (yield self.gp._layer_srid(stored))
        else:
            source = _returned_srid(first.result)
        if source is None or source == target.srid:
            return None
        params = {"fromSrid": str(source), "toSrid": target.to_srid_str()}
        return PlannedStep("reproject", REPROJECT_PROCESS_ID, params=params)


def drive_sync(program: ChainProgram) -> ChainRunResult:
    """Run *program* on a synchronous client, whose calls have already returned."""
    answer = None
    while True:
        try:
            answer = program.send(answer)
        except StopIteration as finished:
            return cast(ChainRunResult, finished.value)


async def drive_async(program: ChainProgram) -> ChainRunResult:
    """Run *program* on an asynchronous client by awaiting its calls."""
    answer = None
    while True:
        try:
            call = program.send(answer)
        except StopIteration as finished:
            return cast(ChainRunResult, finished.value)
        answer = await call
