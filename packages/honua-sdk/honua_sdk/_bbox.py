"""Validate bounding boxes and write them as request text without losing precision."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from numbers import Integral

from .errors import HonuaInvalidArgumentError

_AXES_BY_SIZE = {4: 2, 6: 3}
_MAX_DECIMAL_EXPONENT = 1000
_SIZE_DESCRIPTIONS = {
    4: "4 values (minx, miny, maxx, maxy)",
    6: "6 values (minx, miny, minz, maxx, maxy, maxz)",
}


@dataclass(frozen=True)
class BboxRule:
    """What one protocol accepts as a bounding box, and what its errors call it."""

    label: str = "bbox"
    sizes: tuple[int, ...] = (4, 6)
    longitude_axis: int = 0


DEFAULT_RULE = BboxRule()
FLAT_RULE = BboxRule(sizes=(4,))


def format_coordinate(value: float | Decimal) -> str:
    """Write *value* so that it reads back exactly, never in exponent notation."""
    coordinate = _exact_decimal(value)
    try:
        bounded = _is_bounded_decimal(coordinate)
    except (OverflowError, InvalidOperation):
        bounded = False
    if not bounded:
        raise HonuaInvalidArgumentError(f"Coordinate must be a bounded finite number; got {value!r}.")
    return format(Decimal(0) if coordinate.is_zero() else coordinate, "f")


def parse_bbox(
    bbox: str | Sequence[float],
    rule: BboxRule = DEFAULT_RULE,
) -> tuple[Decimal, ...]:
    """Return the coordinates of *bbox*, lower corner first.

    Raises :class:`ValueError` when the box breaks *rule*, a value is not a finite
    number, or a lower bound exceeds its upper bound. The longitude axis may run
    from a positive to a negative value: that is how a box crossing the
    antimeridian is written.
    """
    label = rule.label
    if isinstance(bbox, str) and not bbox.strip():
        raise HonuaInvalidArgumentError(f"{label} must not be empty.")
    if isinstance(bbox, (bytes, bytearray, memoryview)) or not isinstance(bbox, Iterable):
        raise HonuaInvalidArgumentError(f"{label} must be text or a sequence of numbers.")
    parts: Iterable[object] = bbox.split(",") if isinstance(bbox, str) else bbox
    coordinates = tuple(_finite_coordinate(part, label) for part in parts)
    if len(coordinates) not in rule.sizes:
        expected = " or ".join(_SIZE_DESCRIPTIONS[size] for size in rule.sizes)
        raise HonuaInvalidArgumentError(f"{label} must contain {expected}; got {len(coordinates)}.")
    axes = _AXES_BY_SIZE[len(coordinates)]
    lower, upper = coordinates[:axes], coordinates[axes:]
    for axis, (low, high) in enumerate(zip(lower, upper, strict=True)):
        crosses_antimeridian = axis == rule.longitude_axis and low > 0 > high
        if low > high and not crosses_antimeridian:
            raise HonuaInvalidArgumentError(f"{label} lower bounds must not exceed upper bounds.")
    return coordinates


def format_bbox(
    bbox: str | Sequence[float],
    rule: BboxRule = DEFAULT_RULE,
) -> str:
    """Validate *bbox* with :func:`parse_bbox` and return it as comma-separated text."""
    coordinates = parse_bbox(bbox, rule)
    return ",".join(format_coordinate(value) for value in coordinates)


def _is_bounded_decimal(coordinate: Decimal) -> bool:
    if not math.isfinite(coordinate):
        return False
    exponent = coordinate.as_tuple().exponent
    return (
        isinstance(exponent, int)
        and abs(exponent) <= _MAX_DECIMAL_EXPONENT
        and abs(coordinate.adjusted()) <= _MAX_DECIMAL_EXPONENT
    )


def _finite_coordinate(value: object, label: str) -> Decimal:
    try:
        coordinate = _exact_decimal(value)
        if _is_bounded_decimal(coordinate):
            return Decimal(0) if coordinate.is_zero() else coordinate
    except (TypeError, ValueError, OverflowError, InvalidOperation):
        pass
    raise HonuaInvalidArgumentError(f"{label} coordinates must be finite numbers; got {value!r}.")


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


__all__ = ["FLAT_RULE", "BboxRule", "format_bbox", "format_coordinate", "parse_bbox"]
