"""The query options that every local file format applies to its rows."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from itertools import islice
from typing import Any

from honua_sdk._bbox import FLAT_RULE, parse_bbox
from honua_sdk.models import QueryFeature

from ._where import as_instant, column_value, parse_where

TimeBound = datetime | str | None
Box = tuple[float, float, float, float]
_ANTIMERIDIAN = 180.0
_ORDER_TERM = re.compile(r'\s*(?P<column>"[^"]+"|[^\W\d]\w*)(?:\s+(?P<direction>asc|desc))?\s*', re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class FileQueryOptions:
    """Select, order and limit the rows of a local file.

    Attributes:
        bbox: ``(xmin, ymin, xmax, ymax)`` in the coordinates of the file. A box over the
            antimeridian runs from a positive to a negative longitude.
        columns: Names of the columns to return, in the letter case of the file.
        max_features: The most rows to return, after the selection and the order.
        where: SQL filter: comparisons, ``IN``, ``BETWEEN``, ``LIKE`` and ``IS NULL``
            joined by ``AND``, ``OR`` and ``NOT``.
        time_field: Name of the column that ``time_range`` applies to.
        time_range: First and last time to return, both included; ``None`` leaves a side open.
            A time without an offset is UTC.
        order_by: ``"name"`` or ``"name desc"`` terms, as a sequence or separated by commas.
            A null sorts above every value.
    """

    bbox: tuple[float, float, float, float] | None = None
    columns: tuple[str, ...] | None = None
    max_features: int | None = None
    where: str | None = None
    time_field: str | None = None
    time_range: tuple[TimeBound, TimeBound] | None = None
    order_by: str | Sequence[str] | None = None

    def __post_init__(self) -> None:
        if self.max_features is not None and self.max_features < 0:
            raise ValueError(f"max_features must not be negative; got {self.max_features}.")
        _ = self.boxes

    @property
    def boxes(self) -> tuple[Box, ...]:
        """The areas that ``bbox`` covers: none without one, and two for a box over the antimeridian."""
        if self.bbox is None:
            return ()
        west, south, east, north = map(float, parse_bbox(self.bbox, FLAT_RULE))
        if west <= east:
            return ((west, south, east, north),)
        if west > _ANTIMERIDIAN or east < -_ANTIMERIDIAN:
            raise ValueError("A bbox that runs from a positive to a negative value must hold longitudes.")
        return (west, south, _ANTIMERIDIAN, north), (-_ANTIMERIDIAN, south, east, north)

    @property
    def needs_every_row(self) -> bool:
        """Whether the selection reads columns, so that a file reader cannot limit rows or columns itself."""
        return bool(self.where or self.time_range or self.order_by)


def multi_polygon(boxes: Iterable[Box]) -> dict[str, Any]:
    """Return *boxes* as one GeoJSON geometry."""
    rings = [
        [(west, south), (east, south), (east, north), (west, north), (west, south)]
        for west, south, east, north in boxes
    ]
    return {"type": "MultiPolygon", "coordinates": [[ring] for ring in rings]}


def select_rows(rows: Iterable[QueryFeature], options: FileQueryOptions) -> tuple[QueryFeature, ...]:
    """Return the rows that the filter and the time range select, in order, with the requested columns."""
    selected = _matching_rows(rows, options)
    if options.order_by:
        selected = iter(_ordered(list(selected), options.order_by))
    limited = tuple(islice(selected, options.max_features))
    if options.columns is None or not limited:
        return limited
    columns = frozenset(options.columns)
    for missing in sorted(columns.difference(limited[0].properties)):
        raise ValueError(f"The file has no column {missing!r}.")
    return tuple(
        replace(row, properties={name: value for name, value in row.properties.items() if name in columns})
        for row in limited
    )


def _matching_rows(rows: Iterable[QueryFeature], options: FileQueryOptions) -> Iterator[QueryFeature]:
    tests: list[Callable[[Mapping[str, Any]], bool | None]] = []
    if options.where:
        tests.append(parse_where(options.where))
    if options.time_range:
        tests.append(_time_test(options.time_field, options.time_range))
    return (row for row in rows if all(test(row.properties) for test in tests))


def _time_test(
    time_field: str | None, time_range: tuple[TimeBound, TimeBound]
) -> Callable[[Mapping[str, Any]], bool]:
    if not time_field:
        raise ValueError("A time_range needs the time_field that it applies to.")
    first, last = (None if bound is None else as_instant(bound) for bound in time_range)

    def in_range(row: Mapping[str, Any]) -> bool:
        value = column_value(row, time_field)
        if value is None:
            return False
        instant = as_instant(value)
        return (first is None or first <= instant) and (last is None or instant <= last)

    return in_range


def _ordered(rows: list[QueryFeature], order_by: str | Sequence[str]) -> list[QueryFeature]:
    terms = order_by.split(",") if isinstance(order_by, str) else order_by
    for term in reversed(terms):
        parts = _ORDER_TERM.fullmatch(term)
        if parts is None:
            raise ValueError(f"Cannot read the order {term!r}. Use a column name with an optional ASC or DESC.")
        descending = (parts["direction"] or "").lower() == "desc"
        rows.sort(key=_column_sort_key(parts["column"].strip('"')), reverse=descending)
    return rows


def _column_sort_key(column: str) -> Callable[[QueryFeature], tuple[bool, Any]]:
    def sort_key(row: QueryFeature) -> tuple[bool, Any]:
        value = column_value(row.properties, column)
        return value is None, as_instant(value) if isinstance(value, date) else value

    return sort_key


__all__ = ["FileQueryOptions", "multi_polygon", "select_rows"]
