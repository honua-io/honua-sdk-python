"""Project local receipt directories into ``honua.job-diagnostics/v1``."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from honua_sdk._page_walk import PagePosition, PageReading
from honua_sdk._page_walker import walk_pages
from honua_sdk._redaction import redact_text

from ._client import _cursor_at, _event_page_reading, _event_window
from ._coerce import (
    DEFAULT_EVENT_LIMIT,
    SCHEMA_ID,
    GpDiagnosticsUsageError,
    JsonObject,
    _optional_text,
    _required_text,
    _validate_events,
)
from ._local_journal import (
    _artifact_file,
    _elapsed,
    _event_from_record,
    _generated_at,
    _read_journal,
    _read_json_object,
    _receipt_directory,
    _record_time,
    _select_records,
)
from ._models import JobDiagnostics, parse_job_diagnostics


def load_local_receipt(
    path: str | Path,
    *,
    events: int = DEFAULT_EVENT_LIMIT,
    event_cursor: str | None = None,
) -> JobDiagnostics:
    """Project a local receipt directory into one diagnostics page.

    Reads only the receipt directory. It does not open a socket or read
    credentials.
    """
    return parse_job_diagnostics(_local_document(Path(path), events=events, event_cursor=event_cursor))


def iter_local_event_pages(
    path: str | Path,
    *,
    events: int = DEFAULT_EVENT_LIMIT,
    event_cursor: str | None = "start",
) -> Iterator[JobDiagnostics]:
    """Yield bounded local event pages without dropping cursors or evidence."""
    directory = _receipt_directory(Path(path))

    def fetch(position: PagePosition) -> PageReading[JobDiagnostics]:
        cursor = _cursor_at(position, event_cursor)
        return _event_page_reading(
            parse_job_diagnostics(_local_document(directory, events=events, event_cursor=cursor))
        )

    yield from walk_pages(fetch, _event_window(events, event_cursor))


def local_receipt_directory(target: str) -> Path | None:
    """Return a receipt directory, or None when *target* is a remote job id."""
    path = Path(target).expanduser()
    looks_like_path = target.startswith(("/", ".", "~")) or "/" in target or "\\" in target
    if looks_like_path:
        if not path.exists():
            raise GpDiagnosticsUsageError(f"local receipt path does not exist: {target}")
        return _receipt_directory(path)
    if path.is_dir() or (path.is_file() and path.name == "receipt.json"):
        return _receipt_directory(path)
    return None


def _local_document(path: Path, *, events: int, event_cursor: str | None) -> JsonObject:
    directory = _receipt_directory(path)
    receipt = _read_json_object(directory / "receipt.json")
    limit = _validate_events(events)
    records, skipped = _read_journal(directory, receipt)
    selected, total, next_cursor, mode = _select_records(records, limit=limit, event_cursor=event_cursor)
    missing: list[str] = []
    truncated: list[str] = []
    notes = ["local receipt; no server authorization view was consulted and no credentials were read"]
    if skipped:
        notes.append(f"{skipped} journal lines were not honua.gp.events/v1 records and were not read as events")
    document: JsonObject = {
        "schema": SCHEMA_ID,
        "jobId": _required_text(receipt, "runId", "runId"),
        "generatedAt": _generated_at(records),
        "view": "owner",
        "identity": _local_identity(receipt, missing),
        "release": _local_release(receipt, missing),
        "lifecycle": _local_lifecycle(receipt, records),
        "attempt": _local_attempt(records, notes),
        "worker": _local_worker(receipt, missing),
        "steps": _local_steps(records, receipt),
        "events": _local_events(selected, (total, limit, next_cursor, mode), truncated),
        "artifacts": _local_artifacts(directory, receipt, missing),
        "evidence": {"missing": missing, "truncated": truncated, "notes": notes},
        "links": _local_links(receipt, missing),
    }
    failure = _local_failure(receipt, records)
    if failure is not None:
        document["failure"] = failure
    _note_journal_truncation(receipt, truncated)
    return document


def _local_identity(receipt: Mapping[str, Any], missing: list[str]) -> JsonObject:
    entrypoint = _optional_text(receipt.get("entrypoint"))
    run_id = _optional_text(receipt.get("runId")) or "local"
    missing.append("identity.priority: not recorded on the local receipt")
    missing.append("identity.contractVersion: not recorded on the local receipt")
    backend = _optional_text(receipt.get("executionMode")) or "local"
    return {
        "kind": "local",
        "backend": backend,
        "targetKind": "local",
        "workloadName": entrypoint or run_id,
        "resourceRefs": [],
    }


def _local_release(receipt: Mapping[str, Any], missing: list[str]) -> JsonObject:
    entrypoint = _optional_text(receipt.get("entrypoint"))
    absent = ["runtime", "sourceRepository", "sourceRef", "dependencyManifest", "serverVersion"]
    release_missing = [f"release.{name}" for name in absent]
    for name in release_missing:
        missing.append(f"{name}: not recorded on the local receipt")
    state = "partial" if entrypoint else "unavailable"
    release: JsonObject = {"state": state, "processDefinitions": [], "missing": release_missing}
    if entrypoint:
        release["entrypoint"] = entrypoint
    return release


def _local_lifecycle(receipt: Mapping[str, Any], records: Sequence[Mapping[str, Any]]) -> JsonObject:
    status = _optional_text(receipt.get("status")) or ""
    canonical = {
        "succeeded": ("Succeeded", "completed"),
        "failed": ("Failed", "failed"),
        "setupFailed": ("Failed", "failed"),
        "cancelled": ("Cancelled", "cancelled"),
    }.get(status, (status or "unknown", "unknown"))
    started = _record_time(records[0]) if records else _generated_at(records)
    updated = _record_time(records[-1]) if records else started
    terminal = next((record for record in reversed(records) if record.get("kind") == "terminal"), None)
    first_elapsed = _elapsed(records[0] if records else None)
    lifecycle: JsonObject = {
        "status": canonical[0],
        "phase": canonical[1],
        "createdAt": started,
        "updatedAt": updated,
        "timingSource": "measured" if first_elapsed is not None and terminal else "inferred",
    }
    current = _optional_text(receipt.get("failedPhase"))
    if current:
        lifecycle["currentPhase"] = current
    if terminal is not None:
        lifecycle["completedAt"] = _record_time(terminal)
        elapsed = _elapsed(terminal)
        if elapsed is not None:
            lifecycle["durationMs"] = elapsed
    return lifecycle


def _local_attempt(records: Sequence[Mapping[str, Any]], notes: list[str]) -> JsonObject:
    token = next(
        (str(record.get("attempt")) for record in records if record.get("attempt") is not None),
        "local",
    )
    number = int(token) if token.isdigit() else 1
    if not token.isdigit():
        notes.append(f"journal attempt identity: {token}")
    return {
        "number": number,
        "retry": {
            "allowed": False,
            "disabledReason": "local receipt; the server retry route was not called",
            "requiresApproval": False,
            "wouldRepeat": (
                "re-running the same local command repeats this attempt on this machine; no server retry is recorded"
            ),
        },
    }


def _local_worker(receipt: Mapping[str, Any], missing: list[str]) -> JsonObject:
    status = _optional_text(receipt.get("status")) or ""
    terminal = status in {"succeeded", "failed", "setupFailed", "cancelled"}
    missing.append("worker.heartbeatIntervalSeconds: not recorded on the local receipt")
    missing.append("worker.heartbeatTimeoutSeconds: not recorded on the local receipt")
    if terminal:
        return {
            "liveness": "finished",
            "livenessReason": "local receipt has no heartbeat; the run already reached a terminal status",
        }
    return {
        "liveness": "unknown",
        "livenessReason": "local receipt has no heartbeat and no terminal status",
    }


def _local_failure(
    receipt: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
) -> JsonObject | None:
    status = _optional_text(receipt.get("status")) or ""
    if status not in {"failed", "setupFailed", "cancelled"}:
        return None
    error = receipt.get("error")
    message = ""
    if isinstance(error, Mapping) and isinstance(error.get("message"), str):
        message = error["message"]
    if not message and status == "cancelled":
        message = "local run cancelled"
    message = redact_text(message or "local run failed")
    classification = "cancelled" if status == "cancelled" else "execution_failed"
    if "timeout" in message.lower():
        classification = "timeout"
    failure_record = next((record for record in reversed(records) if record.get("kind") == "failure"), None)
    failure: JsonObject = {
        "message": message,
        "classification": classification,
        "recovery": _local_recovery(status),
    }
    phase = _optional_text(receipt.get("failedPhase"))
    if phase:
        failure["phase"] = phase
    if failure_record is not None and isinstance(failure_record.get("seq"), int):
        failure["stepOrdinal"] = failure_record["seq"]
    exit_code = receipt.get("exitCode")
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        failure["nativeExitCode"] = exit_code
    if message:
        failure["stderrExcerpt"] = message
    return failure


def _local_recovery(status: str) -> str:
    if status == "cancelled":
        return "the local run was cancelled; re-run the local command to repeat it"
    return "fix the reported error and re-run the local command; this receipt cannot be retried on a server"


def _local_steps(records: Sequence[Mapping[str, Any]], receipt: Mapping[str, Any]) -> list[JsonObject]:
    phases = [record for record in records if record.get("kind") == "phase" and isinstance(record.get("phase"), str)]
    failed = _optional_text(receipt.get("failedPhase"))
    steps: list[JsonObject] = []
    for index, record in enumerate(phases):
        nxt = phases[index + 1] if index + 1 < len(phases) else None
        elapsed = _elapsed(record)
        next_elapsed = _elapsed(nxt)
        measured = elapsed is not None and next_elapsed is not None
        step: JsonObject = {
            "ordinal": record.get("seq") if isinstance(record.get("seq"), int) else index,
            "phase": record["phase"],
            "status": "failed" if record.get("phase") == failed else "completed",
            "startedAt": _record_time(record),
            "message": str(record.get("phase")),
            "timingSource": "measured" if measured else "inferred",
        }
        if measured and elapsed is not None and next_elapsed is not None:
            step["durationMs"] = next_elapsed - elapsed
        steps.append(step)
    return steps


def _local_events(
    selected: Sequence[Mapping[str, Any]],
    bounds: tuple[int, int, str | None, str],
    truncated_notes: list[str],
) -> JsonObject:
    total, limit, next_cursor, mode = bounds
    page_truncated = total > len(selected)
    if page_truncated:
        truncated_notes.append(
            f"events: {len(selected)} of {total} returned; use firstCursor to start paging and nextCursor to continue"
        )
    events: JsonObject = {
        "state": "available" if total or selected else "unavailable",
        "items": [_event_from_record(record) for record in selected],
        "totalCount": total,
        "limit": limit,
        "mode": mode,
        "truncated": page_truncated,
    }
    if total:
        events["firstCursor"] = "start"
    if next_cursor is not None:
        events["nextCursor"] = next_cursor
    return events


def _local_artifacts(directory: Path, receipt: Mapping[str, Any], missing: list[str]) -> JsonObject:
    raw_items = receipt.get("artifacts")
    items: list[JsonObject] = []
    if isinstance(raw_items, list):
        for artifact in raw_items:
            if isinstance(artifact, Mapping):
                items.append(_one_artifact(directory, artifact))
    available = sum(1 for item in items if item.get("availability") == "Available")
    unavailable = len(items) - available
    if not items:
        state = "none"
    elif unavailable == 0:
        state = "complete"
    elif available:
        state = "partial"
    else:
        state = "unavailable"
    if unavailable:
        missing.append(f"artifacts: {unavailable} artifact reference(s) could not be resolved")
    return {
        "state": state,
        "items": items,
        "availableCount": available,
        "expiredCount": 0,
        "unavailableCount": unavailable,
    }


def _one_artifact(directory: Path, artifact: Mapping[str, Any]) -> JsonObject:
    raw_name = artifact.get("name")
    name = raw_name if isinstance(raw_name, str) else "artifact"
    raw_path = artifact.get("path")
    relative = raw_path if isinstance(raw_path, str) else name
    item: JsonObject = {
        "artifactId": artifact.get("sha256") if isinstance(artifact.get("sha256"), str) else name,
        "availability": "Available" if _artifact_file(directory, relative) else "Unavailable",
        "label": name,
    }
    size = artifact.get("sizeBytes")
    if isinstance(size, int) and not isinstance(size, bool):
        item["sizeBytes"] = size
    return item


def _local_links(receipt: Mapping[str, Any], missing: list[str]) -> JsonObject:
    missing.append("links: local receipt has no admin job routes")
    journal = _optional_text(receipt.get("events")) or "events.jsonl"
    return {"self": "receipt.json", "logs": journal, "artifacts": "artifacts", "steps": journal}


def _note_journal_truncation(receipt: Mapping[str, Any], truncated: list[str]) -> None:
    if receipt.get("eventsTruncated") is True:
        dropped = receipt.get("eventsDropped")
        count = dropped if isinstance(dropped, int) and not isinstance(dropped, bool) else 0
        truncated.append(f"events: receipt eventsTruncated is true; {count} records were dropped by the journal cap")
