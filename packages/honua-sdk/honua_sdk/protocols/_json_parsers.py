"""Shared JSON response parsing primitives for protocol codecs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk.errors import HonuaError


def opt_str(payload: Mapping[str, Any], key: str) -> str | None:
    """Return a string field when present and typed as ``str``, else ``None``."""
    value = payload.get(key)
    return value if isinstance(value, str) else None


def req_str(payload: Mapping[str, Any], key: str, error_cls: type[HonuaError]) -> str:
    """Return a required string field or raise ``error_cls``."""
    value = payload.get(key)
    if not isinstance(value, str):
        raise error_cls(f"Expected string field {key!r} in server response.")
    return value


def opt_int(payload: Mapping[str, Any], key: str, error_cls: type[HonuaError]) -> int | None:
    """Return an optional non-boolean integer field or raise ``error_cls``."""
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise error_cls(f"Expected integer field {key!r} in server response.")
    return value


def req_int(payload: Mapping[str, Any], key: str, error_cls: type[HonuaError]) -> int:
    """Return an integer field defaulting to ``0`` when absent, raising on bad types."""
    value = opt_int(payload, key, error_cls)
    return 0 if value is None else value


def opt_float(payload: Mapping[str, Any], key: str, error_cls: type[HonuaError]) -> float | None:
    """Return an optional non-boolean numeric field as ``float`` or raise ``error_cls``."""
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise error_cls(f"Expected numeric field {key!r} in server response.")
    return float(value)


def str_tuple(raw: Any) -> tuple[str, ...]:
    """Coerce a JSON sequence of strings into a ``tuple[str, ...]``."""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(str(item) for item in raw if isinstance(item, str))


def int_tuple(raw: Any) -> tuple[int, ...]:
    """Coerce a JSON sequence of non-boolean integers into a ``tuple[int, ...]``."""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(int(item) for item in raw if isinstance(item, int) and not isinstance(item, bool))


def dict_tuple(raw: Any) -> tuple[Mapping[str, Any], ...]:
    """Coerce a JSON sequence of mappings into a ``tuple[Mapping[str, Any], ...]``."""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(dict(item) for item in raw if isinstance(item, Mapping))


def bool_default_false(payload: Mapping[str, Any], key: str, error_cls: type[HonuaError]) -> bool:
    """Return a boolean field defaulting to ``False`` when absent, raising on non-bool values."""
    if key not in payload:
        return False
    value = payload[key]
    if not isinstance(value, bool):
        raise error_cls(f"Expected boolean field {key!r} in server response.")
    return value


def bool_default_true(payload: Mapping[str, Any], key: str, error_cls: type[HonuaError]) -> bool:
    """Return a boolean field defaulting to ``True`` when absent, raising on non-bool values."""
    if key not in payload:
        return True
    value = payload[key]
    if not isinstance(value, bool):
        raise error_cls(f"Expected boolean field {key!r} in server response.")
    return value
