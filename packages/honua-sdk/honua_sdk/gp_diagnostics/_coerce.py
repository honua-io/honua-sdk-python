"""Constants, exceptions, and validation helpers for job diagnostics."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from honua_sdk.errors import HonuaError

SCHEMA_ID = "honua.job-diagnostics/v1"
DEFAULT_EVENT_LIMIT = 50
MAX_EVENT_LIMIT = 500

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_UNAUTHORIZED = 3
EXIT_MISSING = 4
EXIT_EXPIRED = 5
EXIT_INTERRUPTED = 6

JsonObject = dict[str, Any]


class GpDiagnosticsContractError(HonuaError):
    """The payload is not a ``honua.job-diagnostics/v1`` document."""


class GpDiagnosticsUsageError(HonuaError):
    """The inspect or logs command was invoked incorrectly."""


def _validate_events(events: int) -> int:
    if isinstance(events, bool) or not isinstance(events, int) or events < 1 or events > MAX_EVENT_LIMIT:
        raise ValueError(f"events must be an integer between 1 and {MAX_EVENT_LIMIT}")
    return events


def _required_text(raw: Mapping[str, Any], key: str, label: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise GpDiagnosticsUsageError(f"local receipt is missing {label}")
    return value


def _optional_text(value: Any) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def _section(document: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = document.get(key)
    return value if isinstance(value, Mapping) else {}


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise GpDiagnosticsContractError(f"{label} must be an object")
    return value


def _require_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise GpDiagnosticsContractError(f"{label} must be a boolean")
    return value


def _require_strings(value: Any, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise GpDiagnosticsContractError(f"{label} must be an array of strings")
    return tuple(value)


def _string_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _required_count(value: Any) -> int:
    parsed = _optional_int(value)
    return parsed if parsed is not None else 0


def _optional_cursor(value: Any) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None
