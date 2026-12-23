"""Validate bounding boxes and write them as request text without losing precision."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from decimal import Decimal, InvalidOperation
from numbers import Integral

_AXES_BY_SIZE = {4: 2, 6: 3}
_SIZE_DESCRIPTIONS = {
    4: "4 values (minx, miny, maxx, maxy)",
    6: "6 values (minx, miny, minz, maxx, maxy, maxz)",
}


def format_coordinate(value: float | Decimal) -> str:
    """Write *value* so that it reads back exactly, never in exponent notation."""
    return format(_exact_decimal(value), "f")


def parse_bbox(
    bbox: str | Sequence[float],
    *,
    label: str = "bbox",
    sizes: Sequence[int] = (4, 6),
) -> tuple[Decimal, ...]:
    """Return the coordinates of *bbox*, lower corner first.

    Raises :class:`ValueError` when the number of values is not in *sizes*, a
    value is not a finite number, or a lower bound exceeds its upper bound. A
    first axis that runs from a positive to a negative value is accepted: that
    is how a box crossing the antimeridian is written.
    """
    if isinstance(bbox, str) and not bbox.strip():
        raise ValueError(f"{label} must not be empty.")
    if isinstance(bbox, (bytes, bytearray)):
        raise ValueError(f"{label} must be text or a sequence of numbers.")
    parts: Iterable[object] = bbox.split(",") if isinstance(bbox, str) else bbox
    coordinates = tuple(_finite_coordinate(part, label) for part in parts)
    if len(coordinates) not in sizes:
        expected = " or ".join(_SIZE_DESCRIPTIONS[size] for size in sizes)
        raise ValueError(f"{label} must contain {expected}; got {len(coordinates)}.")
    axes = _AXES_BY_SIZE[len(coordinates)]
    lower, upper = coordinates[:axes], coordinates[axes:]
    crosses_antimeridian = lower[0] > 0 > upper[0]
    if any(low > high for low, high in zip(lower[1:], upper[1:], strict=True)) or (
        lower[0] > upper[0] and not crosses_antimeridian
    ):
        raise ValueError(f"{label} lower bounds must not exceed upper bounds.")
    return coordinates


def format_bbox(
    bbox: str | Sequence[float],
    *,
    label: str = "bbox",
    sizes: Sequence[int] = (4, 6),
) -> str:
    """Validate *bbox* with :func:`parse_bbox` and return it as comma-separated text."""
    return ",".join(format_coordinate(value) for value in parse_bbox(bbox, label=label, sizes=sizes))


def _finite_coordinate(value: object, label: str) -> Decimal:
    try:
        coordinate = _exact_decimal(value)
        if math.isfinite(coordinate):
            return coordinate
    except (TypeError, ValueError, OverflowError, InvalidOperation):
        pass
    raise ValueError(f"{label} coordinates must be finite numbers; got {value!r}.")


def _exact_decimal(value: object) -> Decimal:
    if isinstance(value, bool):
        raise TypeError("A coordinate must be a number.")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, str):
        return Decimal(value.strip())
    if isinstance(value, Integral):
        return Decimal(int(value))
    return Decimal(repr(float(value)))  # type: ignore[arg-type]


__all__ = ["format_bbox", "format_coordinate", "parse_bbox"]
