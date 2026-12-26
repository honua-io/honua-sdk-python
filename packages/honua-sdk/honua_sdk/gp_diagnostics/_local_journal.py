"""Local receipt journal reader, event decoding, and cursor helpers."""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from honua_sdk._redaction import redact_text

from ._coerce import GpDiagnosticsUsageError, JsonObject, _optional_text


def _event_from_record(record: Mapping[str, Any]) -> JsonObject:
    kind = str(record.get("kind") or "log")
    message = redact_text(_record_message(record))
    level = "Info"
    if kind == "failure" or (kind == "terminal" and record.get("status") != "succeeded"):
        level = "Error"
    elif kind == "truncated" or (kind == "log" and record.get("level") == "warning"):
        level = "Warning"
    entry: JsonObject = {"timestamp": _record_time(record), "level": level, "message": message}
    phase = record.get("phase")
    if isinstance(phase, str) and phase:
        entry["phase"] = phase
    metadata: JsonObject = {}
    for key in ("kind", "seq", "attempt", "elapsedMs"):
        if record.get(key) is not None:
            metadata[f"honua.event.{key}"] = str(record[key])
    if metadata:
        entry["metadata"] = metadata
    return entry


def _record_message(record: Mapping[str, Any]) -> str:
    kind = record.get("kind")
    message = record.get("message")
    if kind == "log" and isinstance(message, str):
        return message
    if kind == "failure":
        return _failure_record_message(record)
    rendered = _simple_kind_message(kind, record)
    if rendered is not None:
        return rendered
    if isinstance(record.get("phase"), str):
        return str(record["phase"])
    return str(kind)


def _failure_record_message(record: Mapping[str, Any]) -> str:
    error = record.get("error")
    if isinstance(error, Mapping):
        message = error.get("message")
        if isinstance(message, str):
            return message
    return "failure"


def _simple_kind_message(kind: Any, record: Mapping[str, Any]) -> str | None:
    if kind == "terminal":
        return f"terminal {record.get('status')}"
    if kind == "truncated":
        return f"truncated dropped={record.get('dropped')}"
    if kind == "artifact":
        artifact = record.get("artifact")
        name = artifact.get("name") if isinstance(artifact, Mapping) else "artifact"
        return f"artifact {name}"
    if kind == "progress":
        return f"progress {record.get('percent')}"
    return None


def _select_records(
    records: Sequence[Mapping[str, Any]],
    *,
    limit: int,
    event_cursor: str | None,
) -> tuple[list[Mapping[str, Any]], int, str | None, str]:
    total = len(records)
    if event_cursor is None:
        start = max(0, total - limit)
        return list(records[start:]), total, None, "tail"
    start = 0 if event_cursor == "start" else _decode_cursor(event_cursor)
    if start > total:
        raise GpDiagnosticsUsageError("Invalid diagnostic event cursor.")
    selected = list(records[start : start + limit])
    next_offset = start + len(selected)
    next_cursor = _encode_cursor(next_offset) if next_offset < total else None
    return selected, total, next_cursor, "page"


def _encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"v1:{offset}".encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> int:
    padded = cursor + ("=" * (-len(cursor) % 4))
    try:
        text = base64.urlsafe_b64decode(padded.encode()).decode()
        prefix, raw_offset = text.split(":", 1)
        offset = int(raw_offset)
    except (ValueError, binascii.Error, UnicodeError):
        raise GpDiagnosticsUsageError("Invalid diagnostic event cursor.") from None
    if prefix != "v1" or offset < 0:
        raise GpDiagnosticsUsageError("Invalid diagnostic event cursor.")
    return offset


def _read_journal(directory: Path, receipt: Mapping[str, Any]) -> tuple[list[JsonObject], int]:
    name = _optional_text(receipt.get("events")) or "events.jsonl"
    path = _artifact_file(directory, name)
    if path is None:
        return [], 0
    records: list[JsonObject] = []
    skipped = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            skipped += 1
            continue
        if isinstance(value, dict) and value.get("v") == 1 and isinstance(value.get("kind"), str):
            records.append(value)
        else:
            skipped += 1
    return records, skipped


def _receipt_directory(path: Path) -> Path:
    if path.is_file() and path.name == "receipt.json":
        return path.parent
    if path.is_dir() and (path / "receipt.json").is_file():
        return path
    raise GpDiagnosticsUsageError(f"{path} is not a local receipt directory")


def _read_json_object(path: Path) -> JsonObject:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GpDiagnosticsUsageError(f"could not read {path.name}") from exc
    if not isinstance(value, dict):
        raise GpDiagnosticsUsageError(f"{path.name} must be a JSON object")
    return value


def _artifact_file(directory: Path, relative: str) -> Path | None:
    parts = Path(relative).parts
    if not relative or relative.startswith(("/", "\\")) or ".." in parts:
        return None
    candidate = (directory / relative).resolve()
    try:
        candidate.relative_to(directory.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _generated_at(records: Sequence[Mapping[str, Any]]) -> str:
    if records:
        return _record_time(records[-1])
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _record_time(record: Mapping[str, Any] | None) -> str:
    if record is not None:
        stamp = record.get("at")
        if isinstance(stamp, str):
            return stamp
    return _generated_at(())


def _elapsed(record: Mapping[str, Any] | None) -> int | None:
    if record is None:
        return None
    value = record.get("elapsedMs")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None
