"""Typed projection view classes and parser for ``honua.job-diagnostics/v1``."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from honua_sdk.models._helpers import _non_empty_str as _optional_cursor
from honua_sdk.models._helpers import _strict_int as _optional_int

from ._coerce import (
    SCHEMA_ID,
    GpDiagnosticsContractError,
    JsonObject,
    _require_bool,
    _require_mapping,
    _require_strings,
    _required_count,
    _section,
    _string_tuple,
)


class LogEntryView:
    """One ``events.items`` record from the projection."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._raw = raw

    @property
    def timestamp(self) -> str:
        value = self._raw.get("timestamp")
        return value if isinstance(value, str) else ""

    @property
    def level(self) -> str:
        value = self._raw.get("level")
        return value if isinstance(value, str) else ""

    @property
    def message(self) -> str:
        value = self._raw.get("message")
        return value if isinstance(value, str) else ""

    @property
    def phase(self) -> str | None:
        value = self._raw.get("phase")
        return value if isinstance(value, str) and value else None


class FailureView:
    """The projection's ``failure`` object, when the job recorded one."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._raw = raw

    @property
    def message(self) -> str:
        value = self._raw.get("message")
        return value if isinstance(value, str) else ""

    @property
    def classification(self) -> str:
        value = self._raw.get("classification")
        return value if isinstance(value, str) else ""

    @property
    def phase(self) -> str | None:
        value = self._raw.get("phase")
        return value if isinstance(value, str) and value else None

    @property
    def step_ordinal(self) -> int | None:
        return _optional_int(self._raw.get("stepOrdinal"))

    @property
    def recovery(self) -> str:
        value = self._raw.get("recovery")
        return value if isinstance(value, str) else ""


class RetryView:
    """``attempt.retry`` from the projection."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._raw = raw

    @property
    def allowed(self) -> bool:
        value = self._raw.get("allowed")
        return value if isinstance(value, bool) else False

    @property
    def disabled_reason(self) -> str | None:
        value = self._raw.get("disabledReason")
        return value if isinstance(value, str) and value else None

    @property
    def would_repeat(self) -> str:
        value = self._raw.get("wouldRepeat")
        return value if isinstance(value, str) else ""


class AttemptView:
    """``attempt`` from the projection."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._raw = raw

    @property
    def number(self) -> int:
        value = _optional_int(self._raw.get("number"))
        return value if value is not None else 0

    @property
    def max_attempts(self) -> int | None:
        return _optional_int(self._raw.get("maxAttempts"))

    @property
    def retry(self) -> RetryView:
        raw = self._raw.get("retry")
        return RetryView(raw if isinstance(raw, Mapping) else {})


class EventsView:
    """``events`` from one bounded page, including cursors and truncation."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._raw = raw

    @property
    def state(self) -> str:
        value = self._raw.get("state")
        return value if isinstance(value, str) else ""

    @property
    def items(self) -> tuple[LogEntryView, ...]:
        raw_items = self._raw.get("items")
        if not isinstance(raw_items, list):
            return ()
        return tuple(LogEntryView(item) for item in raw_items if isinstance(item, Mapping))

    @property
    def total_count(self) -> int:
        value = _optional_int(self._raw.get("totalCount"))
        return value if value is not None else len(self.items)

    @property
    def limit(self) -> int:
        value = _optional_int(self._raw.get("limit"))
        return value if value is not None else len(self.items)

    @property
    def truncated(self) -> bool:
        value = self._raw.get("truncated")
        return value if isinstance(value, bool) else False

    @property
    def first_cursor(self) -> str | None:
        return _optional_cursor(self._raw.get("firstCursor"))

    @property
    def next_cursor(self) -> str | None:
        return _optional_cursor(self._raw.get("nextCursor"))

    @property
    def mode(self) -> str:
        value = self._raw.get("mode")
        return value if isinstance(value, str) else ""


class EvidenceView:
    """``evidence.missing``, ``evidence.truncated``, and ``evidence.notes``."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._raw = raw

    @property
    def missing(self) -> tuple[str, ...]:
        return _string_tuple(self._raw.get("missing"))

    @property
    def truncated(self) -> tuple[str, ...]:
        return _string_tuple(self._raw.get("truncated"))

    @property
    def notes(self) -> tuple[str, ...]:
        return _string_tuple(self._raw.get("notes"))


class ArtifactsView:
    """Artifact completeness counts from the projection."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._raw = raw

    @property
    def state(self) -> str:
        value = self._raw.get("state")
        return value if isinstance(value, str) else ""

    @property
    def expired_count(self) -> int:
        return _required_count(self._raw.get("expiredCount"))

    @property
    def available_count(self) -> int:
        return _required_count(self._raw.get("availableCount"))

    @property
    def unavailable_count(self) -> int:
        return _required_count(self._raw.get("unavailableCount"))


class LifecycleView:
    """``lifecycle`` phase and status."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._raw = raw

    @property
    def status(self) -> str:
        value = self._raw.get("status")
        return value if isinstance(value, str) else ""

    @property
    def phase(self) -> str:
        value = self._raw.get("phase")
        return value if isinstance(value, str) else ""


class ReleaseView:
    """``release.state`` and the fields the projection says are missing."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._raw = raw

    @property
    def state(self) -> str:
        value = self._raw.get("state")
        return value if isinstance(value, str) else ""


class WorkerView:
    """Worker liveness from the projection."""

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self._raw = raw

    @property
    def liveness(self) -> str:
        value = self._raw.get("liveness")
        return value if isinstance(value, str) else ""

    @property
    def liveness_reason(self) -> str:
        value = self._raw.get("livenessReason")
        return value if isinstance(value, str) else ""


class JobDiagnostics:
    """Typed view of one ``honua.job-diagnostics/v1`` page.

    ``document`` is the projection itself. Rendering and paging read cursors,
    truncation, and missing-evidence markers from that object; they are not
    copied into a second model that can drop them.
    """

    def __init__(self, document: Mapping[str, Any]) -> None:
        self.document: JsonObject = dict(document)

    @property
    def schema(self) -> str:
        value = self.document.get("schema")
        return value if isinstance(value, str) else ""

    @property
    def job_id(self) -> str:
        value = self.document.get("jobId")
        return value if isinstance(value, str) else ""

    @property
    def failure(self) -> FailureView | None:
        raw = self.document.get("failure")
        if not isinstance(raw, Mapping):
            return None
        return FailureView(raw)

    @property
    def attempt(self) -> AttemptView:
        return AttemptView(_section(self.document, "attempt"))

    @property
    def events(self) -> EventsView:
        return EventsView(_section(self.document, "events"))

    @property
    def evidence(self) -> EvidenceView:
        return EvidenceView(_section(self.document, "evidence"))

    @property
    def artifacts(self) -> ArtifactsView:
        return ArtifactsView(_section(self.document, "artifacts"))

    @property
    def lifecycle(self) -> LifecycleView:
        return LifecycleView(_section(self.document, "lifecycle"))

    @property
    def release(self) -> ReleaseView:
        return ReleaseView(_section(self.document, "release"))

    @property
    def worker(self) -> WorkerView:
        return WorkerView(_section(self.document, "worker"))


def parse_job_diagnostics(document: Mapping[str, Any]) -> JobDiagnostics:
    """Validate and wrap one projection page without dropping its markers."""
    if not isinstance(document, Mapping):
        raise GpDiagnosticsContractError("job diagnostics document must be an object")
    schema = document.get("schema")
    if schema != SCHEMA_ID:
        raise GpDiagnosticsContractError(f"job diagnostics schema must be {SCHEMA_ID}")
    if not isinstance(document.get("jobId"), str) or not document.get("jobId"):
        raise GpDiagnosticsContractError("job diagnostics jobId is required")
    _require_mapping(document.get("lifecycle"), "lifecycle")
    _require_mapping(document.get("attempt"), "attempt")
    _require_mapping(document.get("events"), "events")
    _require_mapping(document.get("evidence"), "evidence")
    _require_mapping(document.get("artifacts"), "artifacts")
    events = document["events"]
    evidence = document["evidence"]
    _require_bool(events.get("truncated"), "events.truncated")
    _require_strings(evidence.get("missing"), "evidence.missing")
    _require_strings(evidence.get("truncated"), "evidence.truncated")
    _require_strings(evidence.get("notes"), "evidence.notes")
    failure = document.get("failure")
    if failure is not None:
        _require_mapping(failure, "failure")
    return JobDiagnostics(dict(document))
