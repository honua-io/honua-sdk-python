"""OGC API Processes job submit-and-poll helper.

honua-server's ``BuiltInProcessCatalog`` operations all execute as
**asynchronous jobs**: ``POST .../execution`` returns a ``201 Created`` with an
``OgcStatusInfo`` body (``{"jobID": ..., "status": "accepted"}``) rather than an
inline result. The scripting API idiom is synchronous -- ``analysis.Buffer(...)``
returns a ``Result`` whose ``[0]`` is the output path -- so every promoted
process-backed shim must submit the job, poll ``/jobs/{id}`` until it reaches a
terminal state, and surface the outcome scripting-API-style.

This module owns that submit/poll loop. It is deliberately transport-agnostic:
it only calls the four methods every ``OgcProcessesClient`` exposes
(``execute`` / ``job`` / ``job_results``) plus the optional ``dismiss_job`` for
cleanup, so the faked transports used in the test-suite drive the exact same
code path the real ``honua_sdk.protocols.OgcProcessesClient`` does.

OGC job status vocabulary (from honua-server's
``OgcProcessesConversionHelpers.ToOgcStatus``):

* ``accepted`` / ``running`` -- non-terminal, keep polling.
* ``successful`` -- terminal success; results are fetched from ``/results``.
  A 404/410 there (the job record expired or was lost) raises
  ``ExecuteError(error_kind="missing_output")``.
* ``failed`` -- terminal failure; raise ``ExecuteError``.
* ``dismissed`` -- terminal cancellation; raise ``ExecuteError``.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any

from honua_sdk._geoprocessing_lifecycle import NOT_STARTED_HINT

from ._errors import ExecuteError, HonuaGpConfigurationError

# Terminal OGC job states. ``successful`` is the only non-error terminal state.
_TERMINAL_OK = "successful"
_TERMINAL_ERROR = {"failed", "dismissed"}
_TERMINAL = {_TERMINAL_OK, *_TERMINAL_ERROR}

# HTTP statuses of a results fetch for a successful job whose results are gone.
_RESULTS_GONE_STATUSES = frozenset({404, 410})

_LAYER_ID_EXPECTED = "expected non-negative integer layer identifier"

# Default polling envelope. These mirror a conservative scripting-API "wait for the GP
# tool to finish" loop; callers can override per-tool when a process is known to
# be long-running.
DEFAULT_POLL_INTERVAL_SECONDS = 0.5
DEFAULT_TIMEOUT_SECONDS = 600.0


@dataclass(frozen=True)
class JobOutcome:
    """Result of a completed OGC API Processes job.

    ``status_info`` is the final ``/jobs/{id}`` document (or the execute
    response when it was already terminal); ``results`` is the
    ``/jobs/{id}/results`` document for a successful job (``None`` when the
    transport returned no results body).
    """

    job_id: str
    status: str
    status_info: Mapping[str, Any]
    results: Mapping[str, Any] | None


def _job_id(payload: Mapping[str, Any]) -> str | None:
    """Extract the job id from a StatusInfo body.

    honua-server serializes the id as ``jobID`` (OGC StatusInfo schema). We
    also accept ``jobId`` / ``id`` defensively so a transport that normalizes
    casing still works.
    """

    for key in ("jobID", "jobId", "id"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _status(payload: Mapping[str, Any]) -> str:
    status = payload.get("status")
    return status.lower() if isinstance(status, str) else ""


def _validate_polling(function: str, poll_interval: float, timeout: float) -> None:
    if (
        isinstance(poll_interval, bool)
        or not isinstance(poll_interval, (int, float))
        or not math.isfinite(poll_interval)
        or poll_interval < 0
    ):
        raise HonuaGpConfigurationError(f"{function} poll_interval={poll_interval!r} must be finite and >= 0.")
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout < 0
    ):
        raise HonuaGpConfigurationError(f"{function} timeout={timeout!r} must be finite and >= 0.")


def submit_and_wait(
    processes: Any,
    process_id: str,
    inputs: Mapping[str, Any],
    *,
    function: str,
    compat_anchor: str | None = None,
    poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    sleep: Any = time.sleep,
) -> JobOutcome:
    """Submit ``process_id`` and block until the job reaches a terminal state.

    The execution body follows the OGC API Processes ``execute`` schema:
    ``{"inputs": {...}}`` keyed by the process's typed input names. The server
    accepts only ``inputs`` at the top level (``OgcExecuteRequest``), so we do
    not wrap outputs/metadata here -- the layer-aware processes return a new
    artifact addressed by the results document.

    Raises :class:`~honua_gp._errors.ExecuteError` when the job fails, is
    dismissed, or the poll loop exceeds ``timeout``.
    """
    _validate_polling(function, poll_interval, timeout)
    response = processes.execute(process_id, {"inputs": dict(inputs)})
    if not isinstance(response, Mapping):
        raise ExecuteError(
            f"{function} failed: process {process_id} returned a non-mapping execution response.",
            function=function,
            error_kind="protocol",
            compat_anchor=compat_anchor,
        )

    job_id = _job_id(response)
    status = _status(response)

    # A process that supports synchronous execution (the ``geometry.*``
    # family) runs inline unless the client sends ``Prefer: respond-async``:
    # honua-server then answers the execute request with the results document
    # itself -- no StatusInfo, no job to poll.
    if job_id is None and not status and any(str(key).startswith("output") for key in response):
        return JobOutcome(job_id="", status=_TERMINAL_OK, status_info={}, results=response)

    # Some transports return the terminal status inline on the execute response
    # (a fast/synchronous job). Honour that before entering the poll loop.
    if status in _TERMINAL:
        return _finalize(processes, process_id, job_id, status, response, function, compat_anchor)

    if job_id is None:
        raise ExecuteError(
            f"{function} failed: process {process_id} accepted the job but returned no jobID.",
            function=function,
            error_kind="protocol",
            compat_anchor=compat_anchor,
        )

    deadline = time.monotonic() + timeout
    status_info: Mapping[str, Any] = response
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            # Never cancel a server-side job on client timeout: keep its id so callers can resume polling.
            timeout_error = ExecuteError(
                f"{function} timed out after {timeout:g}s waiting for process "
                f"{process_id} job {job_id} {_unfinished_state(status, status_info)} "
                f"The job is still running on the server; resume with client.geoprocessing().job({job_id!r}).",
                function=function,
                error_kind="timeout",
                compat_anchor=compat_anchor,
            )
            timeout_error.job_id = job_id  # type: ignore[attr-defined]
            raise timeout_error
        sleep(min(poll_interval, remaining))
        polled = processes.job(job_id)
        if not isinstance(polled, Mapping):
            raise ExecuteError(
                f"{function} failed: job poll for {job_id} returned a non-mapping response.",
                function=function,
                error_kind="protocol",
                compat_anchor=compat_anchor,
            )
        status_info = polled
        status = _status(polled)
        if status in _TERMINAL:
            return _finalize(processes, process_id, job_id, status, status_info, function, compat_anchor)


def _unfinished_state(status: str, status_info: Mapping[str, Any]) -> str:
    message = status_info.get("message")
    state = f"(last status: {status or 'unknown'}{f', {message}' if message else ''})."
    return f"{state} {NOT_STARTED_HINT}" if status == "accepted" else state


def _finalize(
    processes: Any,
    process_id: str,
    job_id: str | None,
    status: str,
    status_info: Mapping[str, Any],
    function: str,
    compat_anchor: str | None,
) -> JobOutcome:
    if status in _TERMINAL_ERROR:
        message = status_info.get("message")
        detail = f": {message}" if isinstance(message, str) and message else ""
        raise ExecuteError(
            f"{function} failed: process {process_id} job {job_id or '<unknown>'} ended {status}{detail}.",
            function=function,
            error_kind=status,
            compat_anchor=compat_anchor,
        )

    results: Mapping[str, Any] | None = None
    if job_id is not None:
        try:
            fetched = processes.job_results(job_id)
        except Exception as exc:
            if getattr(exc, "status_code", None) not in _RESULTS_GONE_STATUSES:
                raise
            # honua-server answers 404 no-such-job once a successful job's
            # record has left its job store (retention expiry or store loss):
            # the job succeeded, but there is no output left to bind.
            raise ExecuteError(
                f"{function} job {job_id} reported success but its results are no longer available "
                f"({exc}); the output name was not bound to any dataset.",
                function=function,
                error_kind="missing_output",
                compat_anchor=compat_anchor,
                cause=exc,
            ) from exc
        if isinstance(fetched, Mapping):
            results = fetched
    return JobOutcome(
        job_id=job_id or "",
        status=status,
        status_info=status_info,
        results=results,
    )


def refuses_layer_names(error: Exception) -> bool:
    """True for the answer of a server that takes only its own stored id for a layer input."""

    return getattr(error, "status_code", None) == HTTPStatus.BAD_REQUEST and _LAYER_ID_EXPECTED in str(error)
__all__ = [
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "DEFAULT_TIMEOUT_SECONDS",
    "JobOutcome",
    "refuses_layer_names",
    "submit_and_wait",
]
