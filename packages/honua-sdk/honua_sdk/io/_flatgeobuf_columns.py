"""Choose the type of each FlatGeobuf column, so that every value is stored as it is."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from numbers import Integral, Real
from typing import Any, Literal

ColumnKind = Literal["bool", "int", "float", "datetime", "bytes", "str"]
_INT64_LIMIT = 2**63
_MICROSECONDS_IN_A_MILLISECOND = 1000


@dataclass(frozen=True, slots=True)
class Column:
    """The values of one column in their stored form. ``None`` is a missing value."""

    kind: ColumnKind
    values: list[Any]


def native_value(value: Any) -> Any:
    """Return *value* as a plain Python object, and every marker of a missing value as ``None``."""
    if hasattr(value, "item") and not getattr(value, "shape", None):
        # numpy returns a time in nanoseconds as a plain integer, and one in microseconds as a datetime.
        is_time = getattr(getattr(value, "dtype", None), "kind", "") in ("M", "m")
        value = _native_time(value) if is_time else value.item()
    return None if _is_missing(value) else value


def _native_time(value: Any) -> Any:
    """Return *value* as Python stores times, to the microsecond, or as text when that would cut it."""
    in_microseconds = value.astype(f"{value.dtype.kind}8[us]")
    is_whole = in_microseconds == value or in_microseconds != in_microseconds  # noqa: PLR0124 - NaT differs from itself
    return in_microseconds.item() if is_whole else str(value)


def _is_missing(value: Any) -> bool:
    if value is None or type(value).__name__ in ("NAType", "NaTType"):
        return True
    return value.is_nan() if isinstance(value, Decimal) else isinstance(value, float) and math.isnan(value)


def typed_column(raw_values: Iterable[Any]) -> Column:
    """Store *raw_values* as the narrowest type that keeps each of them, or else as text."""
    values = [native_value(value) for value in raw_values]
    present = [value for value in values if value is not None]
    for kind, accepts, convert in _TYPED_STORAGE:
        if present and all(map(accepts, present)):
            return Column(kind, [None if value is None else convert(value) for value in values])
    return Column("str", [None if value is None else _text(value) for value in values])


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_int64(value: Any) -> bool:
    return isinstance(value, Integral) and not isinstance(value, bool) and -_INT64_LIMIT <= int(value) < _INT64_LIMIT


def _is_exact_float(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real | Decimal):
        return False
    try:
        number = float(value)
    except OverflowError:
        return False
    return Decimal(repr(number)) == value if isinstance(value, Decimal) else number == value


def _is_datetime(value: Any) -> bool:
    """Whether *value* is a time that GDAL keeps, which it does to the millisecond."""
    return (
        isinstance(value, datetime)
        and value.microsecond % _MICROSECONDS_IN_A_MILLISECOND == 0
        and not getattr(value, "nanosecond", 0)
    )


def _is_bytes(value: Any) -> bool:
    return isinstance(value, bytes | bytearray | memoryview)


def _keep(value: Any) -> Any:
    return value


_TYPED_STORAGE: tuple[tuple[ColumnKind, Callable[[Any], bool], Callable[[Any], Any]], ...] = (
    ("bool", _is_bool, _keep),
    ("int", _is_int64, int),
    ("float", _is_exact_float, float),
    ("datetime", _is_datetime, _keep),
    ("bytes", _is_bytes, bytes),
)


def _text(value: Any) -> str:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping) or (isinstance(value, Sequence) and not isinstance(value, str | bytes)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


__all__ = ["Column", "ColumnKind", "native_value", "typed_column"]
