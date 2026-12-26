"""The agent tools that run geoprocessing jobs and check on them."""

from __future__ import annotations

from collections.abc import Generator, Mapping
from dataclasses import replace
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

from honua_sdk.errors import HonuaError, HonuaHttpError, HonuaInvalidArgumentError
from honua_sdk.geoprocessing import (
    GeoprocessingJob,
    GeoprocessingJobError,
    GeoprocessingPollError,
    GeoprocessingTimeoutError,
    WaitOptions,
)

from ._layer_tools import compact_process_list
from ._serialization import (
    DEFAULT_JOB_WAIT_SECONDS,
    DispatchOutcome,
    UnconfirmedSubmissionError,
    optional_positive_finite_float,
    parse_gp_execute_args,
    require_str,
    serialize_finished_job,
    serialize_unfinished_job,
)

if TYPE_CHECKING:
    from ._executor import CallContext, ToolGenerator


def list_processes(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    del args
    processes = yield ctx.client.geoprocessing().processes()
    return DispatchOutcome(data=compact_process_list(processes))


def describe_process(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    process_id = require_str(args, "process_id")
    description = yield ctx.client.geoprocessing().describe(process_id)
    return DispatchOutcome(data=description)


def execute_process(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    gp = ctx.client.geoprocessing()
    job, timeout = yield from _submit(gp, args)
    try:
        job = yield from _wait_for_end(gp, job, WaitOptions(timeout=timeout))
        return (yield from _read_outputs(gp, job))
    except GeoprocessingJobError:
        raise
    except (HonuaError, OSError) as error:
        if not job.job_id:
            raise
        return _report_unfinished_job(job, error)


def _submit(gp: Any, args: Mapping[str, Any]) -> Generator[Any, Any, tuple[GeoprocessingJob, float]]:
    """Submit the job that *args* describe and return it with the seconds to wait for it."""
    process_id, inputs, options, timeout = parse_gp_execute_args(args)
    try:
        submitted: GeoprocessingJob = yield gp.submit_request(process_id, inputs, options)
    except (HonuaError, OSError) as error:
        if isinstance(error, HonuaInvalidArgumentError) or _is_refusal(error):
            raise
        raise UnconfirmedSubmissionError(error, str(options.idempotency_key)) from error
    return (submitted if submitted.process_id else replace(submitted, process_id=process_id)), timeout


def _is_refusal(error: Exception) -> bool:
    """Return whether the server answered that it did not take the request.

    After a retry the answer is to the last attempt only, and an earlier one may have started the job.
    """
    return (
        isinstance(error, HonuaHttpError)
        and error.retries == 0
        and HTTPStatus.MULTIPLE_CHOICES <= error.status_code < HTTPStatus.INTERNAL_SERVER_ERROR
        and error.status_code != HTTPStatus.REQUEST_TIMEOUT
    )


def check_job(ctx: CallContext, args: Mapping[str, Any]) -> ToolGenerator:
    timeout = optional_positive_finite_float(args, "timeout_seconds", DEFAULT_JOB_WAIT_SECONDS)
    gp = ctx.client.geoprocessing()
    job = yield gp.job(require_str(args, "job_id"))
    try:
        job = yield from _wait_for_end(gp, job, WaitOptions(timeout=timeout, dismiss_on_cancel=False))
    except (GeoprocessingTimeoutError, GeoprocessingPollError) as error:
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
    return serialize_finished_job(job, results)


def _report_unfinished_job(job: GeoprocessingJob, error: Exception) -> DispatchOutcome:
    last_seen = error.job if isinstance(error, (GeoprocessingTimeoutError, GeoprocessingPollError)) else job
    return serialize_unfinished_job(replace(job, status=last_seen.status), str(error))
