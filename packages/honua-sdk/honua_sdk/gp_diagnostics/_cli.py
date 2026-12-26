"""Command-line entry points and failure mapping for ``honua gp inspect`` / ``logs``."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any, cast

from honua_sdk._redaction import redact_document, redact_text, text_leaf_masker
from honua_sdk.errors import (
    HonuaAuthError,
    HonuaError,
    HonuaHttpError,
    HonuaIncompleteResultError,
    HonuaTransportError,
)

from ._coerce import (
    DEFAULT_EVENT_LIMIT,
    EXIT_ERROR,
    EXIT_EXPIRED,
    EXIT_INTERRUPTED,
    EXIT_MISSING,
    EXIT_OK,
    EXIT_UNAUTHORIZED,
    EXIT_USAGE,
    GpDiagnosticsUsageError,
    _validate_events,
)
from ._format import _error_line, format_event_line, format_job_diagnostics, log_disclosure_lines
from ._local import iter_local_event_pages, load_local_receipt, local_receipt_directory
from ._models import JobDiagnostics

_ENV_BASE_URL = "HONUA_BASE_URL"
_ENV_API_KEY = "HONUA_API_KEY"
ClientFactory = Callable[[argparse.Namespace], Any]


def diagnostics_failure(
    exc: BaseException,
    *,
    stream_started: bool,
    secrets: Sequence[str] = (),
) -> tuple[int, str]:
    """Map a failure to a distinct exit code and a redacted stderr line."""
    if isinstance(exc, GpDiagnosticsUsageError | ValueError):
        return EXIT_USAGE, _error_line(redact_text(str(exc), secrets))
    if isinstance(exc, HonuaAuthError):
        return EXIT_UNAUTHORIZED, _error_line(
            f"unauthorized (HTTP {exc.status_code}): {redact_text(exc.message, secrets)}"
        )
    if isinstance(exc, HonuaHttpError):
        return _http_failure(exc, secrets)
    if isinstance(exc, HonuaIncompleteResultError) or (
        stream_started and isinstance(exc, HonuaTransportError | HonuaError)
    ):
        return EXIT_INTERRUPTED, _error_line(f"log stream interrupted: {redact_text(str(exc), secrets)}")
    if isinstance(exc, HonuaError):
        return EXIT_ERROR, _error_line(redact_text(str(exc), secrets))
    return EXIT_ERROR, _error_line("job diagnostics failed")


def run_gp_diagnostics_command(
    argv: Sequence[str],
    *,
    client_factory: ClientFactory,
    stdout: Any | None = None,
    stderr: Any | None = None,
) -> int:
    """Run ``honua gp inspect`` or ``honua gp logs`` without the devkit."""
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    parsed = _parse_cli(argv, err)
    if isinstance(parsed, int):
        return parsed
    secrets = _cli_secrets(parsed)
    try:
        local = local_receipt_directory(parsed.job)
        if parsed.action == "inspect":
            page = _inspect_page(parsed, local, client_factory)
            if parsed.json:
                _write_inspect_json(page, secrets, out)
            else:
                _write_inspect_text(page, secrets, out)
            return EXIT_OK
        return _stream_logs(_LogStreamTarget(parsed, local, client_factory), (out, err), secrets)
    except Exception as exc:
        code, line = diagnostics_failure(exc, stream_started=False, secrets=secrets)
        err.write(line)
        return code


def _inspect_page(
    args: argparse.Namespace,
    local: Path | None,
    client_factory: ClientFactory,
) -> JobDiagnostics:
    if local is not None:
        return load_local_receipt(local, events=args.events, event_cursor=args.event_cursor)
    _require_base_url(args)
    with client_factory(args) as client:
        page = client.job_diagnostics().diagnostics(args.job, events=args.events, event_cursor=args.event_cursor)
        return cast(JobDiagnostics, page)


@dataclass(frozen=True, slots=True)
class _LogStreamTarget:
    args: argparse.Namespace
    local: Path | None
    client_factory: ClientFactory


def _stream_logs(
    target: _LogStreamTarget,
    streams: tuple[Any, Any],
    secrets: Sequence[str],
) -> int:
    stdout, stderr = streams
    pages: list[JobDiagnostics] = []
    try:
        for page in _log_pages(target.args, target.local, target.client_factory):
            pages.append(page)
            if target.args.json:
                _write_log_page(page, secrets, stdout)
            else:
                for entry in page.events.items:
                    stdout.write(redact_text(format_event_line(entry), secrets) + "\n")
    except Exception as exc:
        code, line = diagnostics_failure(exc, stream_started=bool(pages), secrets=secrets)
        stderr.write(line)
        return code
    if not target.args.json:
        for line in log_disclosure_lines(pages):
            stdout.write(redact_text(line, secrets) + "\n")
    return EXIT_OK


def _log_pages(
    args: argparse.Namespace,
    local: Path | None,
    client_factory: ClientFactory,
) -> Iterator[JobDiagnostics]:
    cursor = "start" if args.event_cursor is None else args.event_cursor
    if local is not None:
        yield from iter_local_event_pages(local, events=args.events, event_cursor=cursor)
        return
    _require_base_url(args)
    with client_factory(args) as client:
        yield from client.job_diagnostics().iter_event_pages(args.job, events=args.events, event_cursor=cursor)


def _write_inspect_json(page: JobDiagnostics, secrets: Sequence[str], stdout: Any) -> None:
    _write_json(redact_document(page.document, text_leaf_masker(secrets)).value, stdout)


def _write_inspect_text(page: JobDiagnostics, secrets: Sequence[str], stdout: Any) -> None:
    stdout.write(redact_text(format_job_diagnostics(page), secrets))


def _write_log_page(page: JobDiagnostics, secrets: Sequence[str], stdout: Any) -> None:
    payload = {
        "jobId": page.job_id,
        "events": page.document.get("events"),
        "evidence": page.document.get("evidence"),
    }
    stdout.write(json.dumps(redact_document(payload, text_leaf_masker(secrets)).value, separators=(",", ":")) + "\n")


def _write_json(document: Mapping[str, Any], stdout: Any) -> None:
    json.dump(document, stdout, indent=2)
    stdout.write("\n")


def _parse_cli(argv: Sequence[str], stderr: Any) -> argparse.Namespace | int:
    parser = argparse.ArgumentParser(prog="honua gp")
    parser.add_argument("action", choices=("inspect", "logs"))
    parser.add_argument("job", help="Remote job id, or a local receipt directory.")
    parser.add_argument("--json", action="store_true", help="Print the projection or event pages as JSON.")
    parser.add_argument("--events", type=int, default=DEFAULT_EVENT_LIMIT, help="Bounded events per page (1-500).")
    parser.add_argument("--event-cursor", default=None, help="Projection eventCursor. Logs default to start.")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--api-key", default=None)
    try:
        args = parser.parse_args(list(argv))
    except SystemExit as exc:
        code = exc.code
        return EXIT_OK if code in (None, 0) else EXIT_USAGE
    try:
        _validate_events(args.events)
    except ValueError as exc:
        stderr.write(_error_line(str(exc)))
        return EXIT_USAGE
    return args


def _cli_secrets(args: argparse.Namespace) -> tuple[str, ...]:
    values = [args.api_key, os.environ.get(_ENV_API_KEY)]
    return tuple(value for value in values if isinstance(value, str) and value)


def _require_base_url(args: argparse.Namespace) -> None:
    if args.base_url or os.environ.get(_ENV_BASE_URL):
        return
    raise GpDiagnosticsUsageError(
        f"a base URL is required (pass --base-url or set {_ENV_BASE_URL})",
    )


def _http_failure(exc: HonuaHttpError, secrets: Sequence[str]) -> tuple[int, str]:
    detail = redact_text(exc.message, secrets)
    status = exc.status_code
    if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        return EXIT_UNAUTHORIZED, _error_line(f"unauthorized (HTTP {status}): {detail}")
    if status == HTTPStatus.NOT_FOUND:
        return EXIT_MISSING, _error_line(f"job not found (HTTP {status}): {detail}")
    if status == HTTPStatus.GONE or "expired" in detail.lower():
        return EXIT_EXPIRED, _error_line(f"expired (HTTP {status}): {detail}")
    return EXIT_ERROR, _error_line(f"HTTP {status}: {detail}")
