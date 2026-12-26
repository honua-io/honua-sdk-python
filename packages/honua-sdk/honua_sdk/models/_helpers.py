"""Shared payload-coercion helpers for the model dataclasses.

These private helpers are imported across the ``honua_sdk.models`` submodules
and were factored out of the former single-file ``models.py`` module. They are
not part of the public API; the canonical public names are re-exported from
:mod:`honua_sdk.models`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk.errors import HonuaInvalidArgumentError


def _sequence_value(value: Any) -> Sequence[Any] | None:
    if isinstance(value, Sequence) and not isinstance(value, str):
        return value
    return None


def _mapping_value(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return dict(value)
    return None


def _optional_str(value: Any) -> str | None:
    return str(value) if value is not None else None


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, (bool, float)):
        raise HonuaInvalidArgumentError(f"Expected a whole number, not {value!r}.")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise HonuaInvalidArgumentError(f"Expected a whole number, not {value!r}.") from exc


def _first_present(payload: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in payload:
            return payload[key]
    return None


def _first_not_none(payload: Mapping[str, Any], *keys: str) -> Any:
    """Return the value for the first key present whose value is not ``None``."""
    for key in keys:
        candidate = payload.get(key)
        if candidate is not None:
            return candidate
    return None


def _non_empty_str(value: Any) -> str | None:
    """Return *value* when it is a non-empty ``str``, otherwise ``None``."""
    return value if isinstance(value, str) and value else None


def _strict_int(value: Any) -> int | None:
    """Return *value* when it is an ``int`` (excluding ``bool``), otherwise ``None``."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _str_tuple(value: Any) -> tuple[str, ...]:
    """Return string items from a non-string/non-bytes sequence, or ``()``."""
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _non_empty_str_tuple(value: Any) -> tuple[str, ...]:
    """Return non-empty string items from a non-string/non-bytes sequence, or ``()``."""
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return ()
    return tuple(item for item in value if isinstance(item, str) and item)
