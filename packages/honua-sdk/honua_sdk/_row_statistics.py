"""Statistics by group that the SDK computes from the rows of a source."""

from __future__ import annotations

import math
import re
import statistics
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from ._geoservices_query import _statistic_definition
from ._query import field_text
from .models import FeatureQuery, QueryFeature

_ORDER_PARAMETERS = {"ogc-features": "sortby", "odata": "$orderby"}
_OFFSET_PARAMETERS = {"ogc-features": "offset", "odata": "$skip"}
_ROW_SELECTION_PARAMETERS = frozenset({"limit", "properties", "$top", "$select", "$apply"})
_ID_FIELDS = frozenset({"objectid", "id"})
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T")


def _comparable(value: Any) -> tuple[int, Any]:
    """Return a key that puts timestamps in time order and keeps values of different kinds apart."""
    if isinstance(value, str) and _TIMESTAMP.match(value):
        try:
            instant = datetime.fromisoformat(value)
        except ValueError:
            return 2, value
        return 1, instant if instant.tzinfo else instant.replace(tzinfo=UTC)
    return (2, value) if isinstance(value, str) else (0, value)


def _total(values: Sequence[int | float]) -> int | float:
    return sum(values) if all(isinstance(value, int) for value in values) else math.fsum(values)


_STATISTICS: Mapping[str, Callable[[Sequence[Any]], Any]] = {
    "count": len,
    "sum": _total,
    "min": lambda values: min(values, key=_comparable),
    "max": lambda values: max(values, key=_comparable),
    "avg": statistics.fmean,
    "stddev": statistics.stdev,
    "var": statistics.variance,
}
_FEWEST_VALUES = {"count": 0, "stddev": 2, "var": 2}
_ANY_VALUE_STATISTICS = frozenset({"count", "min", "max"})


@dataclass(frozen=True)
class _Statistic:
    kind: str
    field: str
    output: str

    @classmethod
    def from_definition(cls, definition: Mapping[str, Any]) -> "_Statistic":
        normalized = _statistic_definition(definition)
        return cls(normalized["statisticType"], normalized["onStatisticField"], normalized["outStatisticFieldName"])

    def of(self, values: Sequence[Any]) -> Any:
        """Return the statistic of the values that are not null, or null when there are too few of them."""
        if len(values) < _FEWEST_VALUES.get(self.kind, 1):
            return None
        if self.kind not in _ANY_VALUE_STATISTICS and not all(_is_number(value) for value in values):
            raise ValueError(f"The {self.kind} of {self.field!r} needs numbers.")
        return _STATISTICS[self.kind](values)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass
class RowStatistics:
    """Collect the rows of a complete read and answer the statistics query that asked for them."""

    query: FeatureQuery
    protocol: str
    rows_read: int = field(default=0, init=False)
    _values: dict[tuple[Any, ...], dict[str, list[Any]]] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        if ignored := _ROW_SELECTION_PARAMETERS.intersection(self.query.extra_params):
            raise ValueError(f"Statistics need every matching row, so leave out {', '.join(sorted(ignored))}.")
        self._statistics = [_Statistic.from_definition(item) for item in self.query.out_statistics or ()]
        group_by = field_text(self.query.group_by) or ""
        self._group_fields = [name for name in map(str.strip, group_by.split(",")) if name]
        self._statistic_fields = {item.field for item in self._statistics}
        self._unseen = set(self._read_fields)

    @property
    def _read_fields(self) -> list[str]:
        return list(dict.fromkeys([*self._group_fields, *sorted(self._statistic_fields)]))

    def rows_query(self) -> FeatureQuery:
        """The read of every matching row. Order, offset and limit apply to the groups instead."""
        group_options = (_ORDER_PARAMETERS[self.protocol], _OFFSET_PARAMETERS[self.protocol])
        return replace(
            self.query,
            fields=self._read_fields,
            limit=0 if self.query.limit == 0 else None,
            extra_params={name: value for name, value in self.query.extra_params.items() if name not in group_options},
        )

    def add(self, features: Iterable[QueryFeature]) -> None:
        for feature in features:
            self.rows_read += 1
            row = self._read(feature)
            for name in self._group_fields:
                if isinstance(row[name], (dict, list)):
                    raise ValueError(f"Rows cannot be grouped by {name!r}, because it holds an object or a list.")
            group = self._values.setdefault(tuple(row[name] for name in self._group_fields), {})
            for name in self._statistic_fields:
                values = group.setdefault(name, [])
                if row[name] is not None:
                    values.append(row[name])

    def _read(self, feature: QueryFeature) -> dict[str, Any]:
        """Return the values of the fields that the query names, in any letter case."""
        stated = {name.casefold(): value for name, value in feature.properties.items()}
        if feature.id is not None:
            stated = {**dict.fromkeys(_ID_FIELDS, feature.id), **stated}
        self._unseen = {name for name in self._unseen if name.casefold() not in stated}
        return {name: stated.get(name.casefold()) for name in self._read_fields}

    def groups(self) -> tuple[list[QueryFeature], bool]:
        """Return the rows of the requested groups, and whether the limit left groups out."""
        if self.rows_read and self._unseen:
            raise ValueError(f"No row of {self.query.source!r} has the field {', '.join(sorted(self._unseen))}.")
        rows = self._ordered(self._group_rows())
        start = int(self.query.extra_params.get(_OFFSET_PARAMETERS[self.protocol]) or 0)
        stop = len(rows) if self.query.limit is None else start + self.query.limit
        selected = [
            QueryFeature(id=None, properties=row, protocol=self.protocol, source=self.query.source)
            for row in rows[start:stop]
        ]
        return selected, stop < len(rows)

    def _group_rows(self) -> list[dict[str, Any]]:
        values = self._values if self._group_fields or self._values else {(): {}}
        return [
            {
                **dict(zip(self._group_fields, key, strict=True)),
                **{item.output: item.of(columns.get(item.field, [])) for item in self._statistics},
            }
            for key, columns in values.items()
        ]

    def _ordered(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Sort by the order of the query, then by the group fields. A null counts as the largest value."""
        order = str(self.query.extra_params.get(_ORDER_PARAMETERS[self.protocol]) or "")
        terms = [*_order_terms(order), *((name, False) for name in self._group_fields)]
        columns = {name.casefold(): name for row in rows[:1] for name in row}
        for name, descending in reversed(terms if rows else []):
            if (column := columns.get(name.casefold())) is None:
                raise ValueError(f"The groups cannot be ordered by {name!r}. They have: {', '.join(columns.values())}.")
            rows.sort(key=lambda row: _nulls_last(row[column]), reverse=descending)
        return rows


def _nulls_last(value: Any) -> tuple[bool, tuple[int, Any]]:
    return (True, (0, 0)) if value is None else (False, _comparable(value))


def _order_terms(order: str) -> Iterator[tuple[str, bool]]:
    """Read ``name``, ``name desc``, ``+name`` and ``-name`` as field and direction."""
    for term in filter(None, map(str.strip, order.split(","))):
        name, *direction = term.split()
        yield name.lstrip("+-"), name.startswith("-") or [word.lower() for word in direction] == ["desc"]


__all__ = ["RowStatistics"]
