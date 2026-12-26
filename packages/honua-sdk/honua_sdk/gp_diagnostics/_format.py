"""Text formatting helpers for ``honua.job-diagnostics/v1``."""

from __future__ import annotations

from collections.abc import Sequence

from ._models import JobDiagnostics, LogEntryView


def format_job_diagnostics(diagnostics: JobDiagnostics) -> str:
    """Render one projection page, leading with phase, attempt, and next action."""
    lines = [
        _lead_line(diagnostics),
        f"next: {_next_action(diagnostics)}",
        "",
        f"job: {diagnostics.job_id}",
        f"status: {diagnostics.lifecycle.status}",
        f"lifecycle phase: {diagnostics.lifecycle.phase}",
        f"worker: {diagnostics.worker.liveness} ({diagnostics.worker.liveness_reason})",
        f"release: {diagnostics.release.state}",
        (
            "artifacts: "
            f"{diagnostics.artifacts.state} "
            f"(expired {diagnostics.artifacts.expired_count}, "
            f"available {diagnostics.artifacts.available_count}, "
            f"unavailable {diagnostics.artifacts.unavailable_count})"
        ),
        _events_line(diagnostics),
    ]
    failure = diagnostics.failure
    if failure is not None:
        lines.append(f"failure: {failure.classification}: {failure.message}")
    lines.extend(_marker_block("missing evidence", diagnostics.evidence.missing))
    lines.extend(_marker_block("truncated", diagnostics.evidence.truncated))
    lines.extend(_marker_block("notes", diagnostics.evidence.notes))
    return "\n".join(lines).rstrip() + "\n"


def format_event_line(entry: LogEntryView) -> str:
    """Render one bounded log event."""
    phase = f" {entry.phase}" if entry.phase else ""
    return f"{entry.timestamp} {entry.level}{phase} {entry.message}"


def log_disclosure_lines(pages: Sequence[JobDiagnostics]) -> tuple[str, ...]:
    """Disclosure lines for truncation, missing evidence, and paging cursors."""
    lines: list[str] = []
    missing: list[str] = []
    for page in pages:
        for item in page.evidence.missing:
            _append_unique(missing, item)
        for item in page.evidence.truncated:
            _append_unique(lines, f"truncated: {item}")
        bits: list[str] = []
        if page.events.first_cursor:
            bits.append(f"firstCursor={page.events.first_cursor}")
        if page.events.next_cursor:
            bits.append(f"nextCursor={page.events.next_cursor}")
        if page.events.truncated and bits:
            _append_unique(lines, "truncated: " + ", ".join(bits))
    lines.extend(_marker_block("missing evidence", missing))
    return tuple(lines)


def _error_line(message: str) -> str:
    text = message if message.startswith("error:") else f"error: {message}"
    return text if text.endswith("\n") else text + "\n"


def _lead_line(diagnostics: JobDiagnostics) -> str:
    failure = diagnostics.failure
    phase = failure.phase if failure is not None and failure.phase else diagnostics.lifecycle.phase
    prefix = "failing phase" if failure is not None else "phase"
    maximum = diagnostics.attempt.max_attempts
    attempt = f"attempt {diagnostics.attempt.number}"
    if maximum is not None:
        attempt = f"{attempt} of {maximum}"
    return f"{prefix} {phase}, {attempt}"


def _next_action(diagnostics: JobDiagnostics) -> str:
    failure = diagnostics.failure
    retry = diagnostics.attempt.retry
    if failure is not None and failure.recovery:
        return failure.recovery
    if retry.allowed and retry.would_repeat:
        return retry.would_repeat
    if retry.disabled_reason:
        return retry.disabled_reason
    if retry.would_repeat:
        return retry.would_repeat
    return "read evidence.missing and evidence.truncated before deciding what to run next"


def _events_line(diagnostics: JobDiagnostics) -> str:
    events = diagnostics.events
    cursor = f"firstCursor={events.first_cursor}" if events.first_cursor else "firstCursor=absent"
    if events.next_cursor:
        cursor = f"{cursor}, nextCursor={events.next_cursor}"
    truncated = "true" if events.truncated else "false"
    return f"events: {events.mode} {len(events.items)} of {events.total_count}, truncated={truncated}, {cursor}"


def _marker_block(title: str, items: Sequence[str]) -> list[str]:
    if not items:
        return []
    return [f"{title}:", *[f"  {item}" for item in items]]


def _append_unique(lines: list[str], line: str) -> None:
    if line not in lines:
        lines.append(line)
