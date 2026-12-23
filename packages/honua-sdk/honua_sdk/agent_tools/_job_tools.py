"""The agent tools that run geoprocessing jobs and check on them."""

from __future__ import annotations

from collections.abc import Generator, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from honua_sdk.errors import HonuaError
from honua_sdk.geoprocessing import GeoprocessingJob, GeoprocessingJobError, GeoprocessingTimeoutError, WaitOptions

from ._serialization import (
    DEFAULT_JOB_WAIT_SECONDS,
    DispatchOutcome,
    optional_positive_finite_float,
    parse_gp_execute_args,
    require_str,
    serialize_job,
    serialize_unfinished_job,
)

if TYPE_CHECKING:
    from ._executor import CallContext, ToolGenerator


def list_processes(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    del args
    processes = yield ctx.client.geoprocessing().processes()
    return DispatchOutcome(data=processes)


def execute_process(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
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


def check_job(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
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


def _read_outputs(gp: Any, job: GeoprocessingJob) -> ToolGenerator:
    results = yield gp.results(job)
    return DispatchOutcome(data={**serialize_job(job), "results": results})


def _report_unfinished_job(job: GeoprocessingJob, error: Exception) -> DispatchOutcome:
    last_seen = error.job if isinstance(error, GeoprocessingTimeoutError) else job
    return serialize_unfinished_job(replace(job, status=last_seen.status), str(error))
