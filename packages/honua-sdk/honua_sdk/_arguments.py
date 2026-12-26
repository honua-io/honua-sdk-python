"""Checks that name the argument at fault, for values that would otherwise fail inside a library."""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping, Sequence
from decimal import Decimal
from numbers import Integral, Real
from typing import Any

import httpx

from .errors import HonuaInvalidArgumentError

#: ``httpx.Timeout`` takes the connect and read limits, and then the write and pool limits.
_TIMEOUT_TUPLE_SIZES = (2, 3, 4)


def address(name: str, value: Any, schemes: Collection[str] = ("http", "https")) -> httpx.URL:
    """Return *value* as an address. The error does not repeat it, because it may hold a password."""
    if isinstance(value, str) and ("\n" in value or "\r" in value):
        raise HonuaInvalidArgumentError(f"`{name}` must not contain newline characters.")
    try:
        url = httpx.URL(value.strip() if isinstance(value, str) else value)
    except (TypeError, httpx.InvalidURL, UnicodeEncodeError):
        url = httpx.URL()
    if url.scheme not in schemes or not url.host:
        starts = " or ".join(f"{scheme}://" for scheme in schemes)
        raise HonuaInvalidArgumentError(f"`{name}` must be a non-empty address with a host, and start with {starts}.")
    return url


def header_text(name: str, value: Any) -> str:
    """Return *value* if a header can hold it. The error does not repeat it, because it may be a credential."""
    if isinstance(value, str) and value.isascii() and (value.isprintable() or value.replace("\t", "").isprintable()):
        return value
    kind = "text with other characters" if isinstance(value, str) else type(value).__name__
    raise HonuaInvalidArgumentError(f"`{name}` must be printable ASCII text for a request header, not {kind}.")


def header_texts(name: str, headers: Mapping[str, Any]) -> None:
    """Raise unless each of *headers* can be sent."""
    for key, value in headers.items():
        header_text(f"name in {name}", key)
        header_text(f"{name}[{key!r}]", value.decode("latin-1") if isinstance(value, bytes) else value)


def field_names(name: str, value: Any) -> str | Sequence[str] | None:
    """Return *value* if it is comma-separated text or a sequence of names."""
    if value is None or isinstance(value, str):
        return value
    names = tuple(value) if isinstance(value, Iterable) and not isinstance(value, bytes | bytearray) else (value,)
    if not all(isinstance(item, str) for item in names):
        raise HonuaInvalidArgumentError(f"`{name}` must be text or a sequence of field names, not {value!r}.")
    return value if isinstance(value, Sequence) else names


def whole_numbers(name: str, value: Any) -> tuple[int, ...]:
    """Return the ids in *value*: comma-separated text, one number, or an iterable of numbers."""
    if isinstance(value, bytes | bytearray | memoryview | Mapping):
        kind = type(value).__name__
        raise HonuaInvalidArgumentError(f"{name} must be whole numbers or comma-separated text; got {kind}.")
    if isinstance(value, str):
        value = value.split(",")
    # An array of no dimensions has ``__iter__`` but holds one value.
    is_one_value = not isinstance(value, Iterable) or getattr(value, "shape", None) == ()
    return tuple(_whole_number(name, item) for item in ((value,) if is_one_value else value))


def _whole_number(name: str, value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise HonuaInvalidArgumentError(f"{name} must be whole numbers; got {value!r}.") from error
    if _is_truth_value(value) or (not isinstance(value, str) and number != value):
        raise HonuaInvalidArgumentError(f"{name} must be whole numbers; got {value!r}.")
    return number


def _is_truth_value(value: Any) -> bool:
    """Whether *value* is a ``bool`` or one of an array library, as the elements of a row mask are."""
    return isinstance(value, bool) or getattr(getattr(value, "dtype", None), "kind", None) == "b"


def finite_number(name: str, value: Any) -> float:
    """Return *value* as a finite number."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise HonuaInvalidArgumentError(f"`{name}` must be a number, not {value!r}.") from error
    if not math.isfinite(number):
        raise HonuaInvalidArgumentError(f"`{name}` must be a finite number, not {value!r}.")
    return number


def retry_count(value: Any) -> int:
    """Return *value* if it can count retries."""
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise HonuaInvalidArgumentError(f"`max_retries` must be a whole number, not {value!r}.")
    return int(value)


def time_limit(value: Any) -> Any:
    """Return *value* in a form that ``httpx.Timeout`` takes: seconds, a tuple of limits, or ``None`` for no limit."""
    if isinstance(value, httpx.Timeout):
        return value
    limits = value if isinstance(value, tuple) and len(value) in _TIMEOUT_TUPLE_SIZES else (value,)
    if all(limit is None or _is_number(limit) for limit in limits):
        # A socket takes the number types of Python only.
        seconds = tuple(None if limit is None else float(limit) for limit in limits)
        return seconds if limits is value else seconds[0]
    raise HonuaInvalidArgumentError(f"`timeout` must be a number of seconds or an httpx.Timeout, not {value!r}.")


def read_limit(value: Any) -> float | None:
    """Return how many seconds *value*, any form of a timeout, allows for a reply."""
    limit = time_limit(value)
    limit = httpx.Timeout(limit) if isinstance(limit, tuple) else limit
    seconds = limit.read if isinstance(limit, httpx.Timeout) else limit
    return None if seconds is None else float(seconds)


def _is_number(value: Any) -> bool:
    return isinstance(value, Real | Decimal) and not isinstance(value, bool)


__all__ = [
    "address",
    "field_names",
    "finite_number",
    "header_text",
    "header_texts",
    "read_limit",
    "retry_count",
    "time_limit",
    "whole_numbers",
]
