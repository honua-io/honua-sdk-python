"""Read ``honua.job-diagnostics/v1`` for GP inspect and logs.

The document is the server projection from
``GET /api/v1/admin/jobs/{jobId}/diagnostics``. This package types and renders
that document. It does not assemble a second diagnostics model. A local run
receipt is projected into the same schema; fields the receipt does not hold
are listed under ``evidence`` and are not invented.

Remote calls use the bound client, so they send the caller's current
credentials and no separate devkit or server checkout. Command output redacts
secrets and never writes credentials to logs.
"""

from __future__ import annotations

from ._cli import ClientFactory, diagnostics_failure, run_gp_diagnostics_command
from ._client import AsyncGpDiagnostics, GpDiagnostics
from ._coerce import (
    DEFAULT_EVENT_LIMIT,
    EXIT_ERROR,
    EXIT_EXPIRED,
    EXIT_INTERRUPTED,
    EXIT_MISSING,
    EXIT_OK,
    EXIT_UNAUTHORIZED,
    EXIT_USAGE,
    MAX_EVENT_LIMIT,
    SCHEMA_ID,
    GpDiagnosticsContractError,
    GpDiagnosticsUsageError,
    JsonObject,
)
from ._format import format_event_line, format_job_diagnostics, log_disclosure_lines
from ._local import iter_local_event_pages, load_local_receipt, local_receipt_directory
from ._models import (
    ArtifactsView,
    AttemptView,
    EventsView,
    EvidenceView,
    FailureView,
    JobDiagnostics,
    LifecycleView,
    LogEntryView,
    ReleaseView,
    RetryView,
    WorkerView,
    parse_job_diagnostics,
)

for _public_name in (
    "ArtifactsView",
    "AsyncGpDiagnostics",
    "AttemptView",
    "EventsView",
    "EvidenceView",
    "FailureView",
    "GpDiagnostics",
    "GpDiagnosticsContractError",
    "GpDiagnosticsUsageError",
    "JobDiagnostics",
    "LifecycleView",
    "LogEntryView",
    "ReleaseView",
    "RetryView",
    "WorkerView",
    "diagnostics_failure",
    "format_event_line",
    "format_job_diagnostics",
    "iter_local_event_pages",
    "load_local_receipt",
    "local_receipt_directory",
    "log_disclosure_lines",
    "parse_job_diagnostics",
    "run_gp_diagnostics_command",
):
    globals()[_public_name].__module__ = __name__
del _public_name

__all__ = [
    "DEFAULT_EVENT_LIMIT",
    "EXIT_ERROR",
    "EXIT_EXPIRED",
    "EXIT_INTERRUPTED",
    "EXIT_MISSING",
    "EXIT_OK",
    "EXIT_UNAUTHORIZED",
    "EXIT_USAGE",
    "MAX_EVENT_LIMIT",
    "SCHEMA_ID",
    "ArtifactsView",
    "AsyncGpDiagnostics",
    "AttemptView",
    "ClientFactory",
    "EventsView",
    "EvidenceView",
    "FailureView",
    "GpDiagnostics",
    "GpDiagnosticsContractError",
    "GpDiagnosticsUsageError",
    "JobDiagnostics",
    "JsonObject",
    "LifecycleView",
    "LogEntryView",
    "ReleaseView",
    "RetryView",
    "WorkerView",
    "diagnostics_failure",
    "format_event_line",
    "format_job_diagnostics",
    "iter_local_event_pages",
    "load_local_receipt",
    "local_receipt_directory",
    "log_disclosure_lines",
    "parse_job_diagnostics",
    "run_gp_diagnostics_command",
]
