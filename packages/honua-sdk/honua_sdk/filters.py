"""Typed cross-protocol filter expressions compiled to SQL, CQL2-text, OData, and gRPC."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_WKT_RE = re.compile(
    r"^(?:POINT|LINESTRING|POLYGON|MULTIPOINT|MULTILINESTRING|MULTIPOLYGON|GEOMETRYCOLLECTION)"
    r"\s*(?:ZM|Z|M)?\s*\([0-9eE+\-.,()\s]+\)$",
    re.IGNORECASE,
)
_BBOX_LEN = 4

Scalar = str | int | float | bool | date | datetime


def _check_field(name: str) -> str:
    if not isinstance(name, str) or not _IDENT_RE.fullmatch(name):
        raise ValueError(f"Invalid filter field identifier: {name!r}.")
    return name


def _check_scalar(value: Any) -> Scalar:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, str, date, datetime)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Filter numeric value must be finite; got {value!r}.")
        return value
    raise TypeError(f"Unsupported filter literal type: {type(value).__name__}.")


def _quote_sql(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _format_iso(value: date | datetime) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.isoformat()
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return value.isoformat()


def _sql_literal(value: Scalar) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (date, datetime)):
        return f"TIMESTAMP {_quote_sql(_format_iso(value))}"
    return _quote_sql(value)


def _cql2_literal(value: Scalar) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, datetime):
        return f"TIMESTAMP({_quote_sql(_format_iso(value))})"
    if isinstance(value, date):
        return f"DATE({_quote_sql(value.isoformat())})"
    return _quote_sql(value)


def _odata_literal(value: Scalar) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (date, datetime)):
        return _format_iso(value)
    return _quote_sql(value)


class FilterExpr:
    """Base class for composable, protocol-neutral filter expressions."""

    def __and__(self, other: FilterExpr) -> FilterExpr:
        return AndExpr(self, other)

    def __or__(self, other: FilterExpr) -> FilterExpr:
        return OrExpr(self, other)

    def __invert__(self) -> FilterExpr:
        return NotExpr(self)


@dataclass(frozen=True, slots=True)
class ComparisonExpr(FilterExpr):
    field: str
    op: str
    value: Scalar

    def __post_init__(self) -> None:
        _check_field(self.field)
        _check_scalar(self.value)


@dataclass(frozen=True, slots=True)
class InExpr(FilterExpr):
    field: str
    values: tuple[Scalar, ...]

    def __post_init__(self) -> None:
        _check_field(self.field)
        if not self.values:
            raise ValueError("is_in() requires at least one literal value.")
        for item in self.values:
            _check_scalar(item)


@dataclass(frozen=True, slots=True)
class NullExpr(FilterExpr):
    field: str
    negated: bool = False

    def __post_init__(self) -> None:
        _check_field(self.field)


@dataclass(frozen=True, slots=True)
class LikeExpr(FilterExpr):
    field: str
    pattern: str

    def __post_init__(self) -> None:
        _check_field(self.field)
        if not isinstance(self.pattern, str):
            raise TypeError("like() pattern must be a string.")


@dataclass(frozen=True, slots=True)
class BetweenExpr(FilterExpr):
    field: str
    low: Scalar
    high: Scalar

    def __post_init__(self) -> None:
        _check_field(self.field)
        _check_scalar(self.low)
        _check_scalar(self.high)


def _has_balanced_parens(text: str) -> bool:
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _has_coordinates(text: str) -> bool:
    return any(ch.isdigit() for ch in text)


@dataclass(frozen=True, slots=True)
class IntersectsExpr(FilterExpr):
    geometry_field: str
    wkt: str

    def __post_init__(self) -> None:
        _check_field(self.geometry_field)
        if not isinstance(self.wkt, str) or not self.wkt.strip():
            raise ValueError("Spatial filter WKT must be a non-empty string.")
        cleaned = self.wkt.strip()
        if not _WKT_RE.fullmatch(cleaned) or not _has_balanced_parens(cleaned) or not _has_coordinates(cleaned):
            raise ValueError(f"Invalid or unsafe WKT geometry for spatial filter: {self.wkt!r}.")


@dataclass(frozen=True, slots=True)
class AndExpr(FilterExpr):
    left: FilterExpr
    right: FilterExpr


@dataclass(frozen=True, slots=True)
class OrExpr(FilterExpr):
    left: FilterExpr
    right: FilterExpr


@dataclass(frozen=True, slots=True)
class NotExpr(FilterExpr):
    expr: FilterExpr


def eq(field: str, value: Scalar) -> ComparisonExpr:
    return ComparisonExpr(field, "=", value)


def ne(field: str, value: Scalar) -> ComparisonExpr:
    return ComparisonExpr(field, "<>", value)


def lt(field: str, value: Scalar) -> ComparisonExpr:
    return ComparisonExpr(field, "<", value)


def le(field: str, value: Scalar) -> ComparisonExpr:
    return ComparisonExpr(field, "<=", value)


def gt(field: str, value: Scalar) -> ComparisonExpr:
    return ComparisonExpr(field, ">", value)


def ge(field: str, value: Scalar) -> ComparisonExpr:
    return ComparisonExpr(field, ">=", value)


def is_in(field: str, values: Sequence[Scalar]) -> InExpr:
    return InExpr(field, tuple(values))


def is_null(field: str) -> NullExpr:
    return NullExpr(field, negated=False)


def not_null(field: str) -> NullExpr:
    return NullExpr(field, negated=True)


def like(field: str, pattern: str) -> LikeExpr:
    return LikeExpr(field, pattern)


def between(field: str, low: Scalar, high: Scalar) -> BetweenExpr:
    return BetweenExpr(field, low, high)


def intersects_wkt(wkt: str, *, geometry_field: str = "geom") -> IntersectsExpr:
    """Create a spatial intersection filter from a WKT geometry string."""
    return IntersectsExpr(geometry_field, wkt.strip())


def intersects_bbox(bbox: Sequence[float], *, geometry_field: str = "geom") -> IntersectsExpr:
    """Create a spatial intersection filter from ``(minx, miny, maxx, maxy)``."""
    if len(bbox) != _BBOX_LEN or any(
        isinstance(v, bool) or not math.isfinite(float(v)) for v in bbox
    ):
        raise ValueError("intersects_bbox() requires 4 finite coordinates (minx, miny, maxx, maxy).")
    minx, miny, maxx, maxy = (float(v) for v in bbox)
    wkt = (
        f"POLYGON(({minx:.15g} {miny:.15g},{maxx:.15g} {miny:.15g},"
        f"{maxx:.15g} {maxy:.15g},{minx:.15g} {maxy:.15g},{minx:.15g} {miny:.15g}))"
    )
    return IntersectsExpr(geometry_field, wkt)


_ODATA_OPS = {"=": "eq", "<>": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}


def to_geoservices_sql(expr: FilterExpr) -> str:
    """Compile ``expr`` to a GeoServices SQL ``where`` clause (rejects spatial predicates)."""
    if isinstance(expr, ComparisonExpr):
        result = f"{expr.field} {expr.op} {_sql_literal(expr.value)}"
    elif isinstance(expr, InExpr):
        items = ", ".join(_sql_literal(v) for v in expr.values)
        result = f"{expr.field} IN ({items})"
    elif isinstance(expr, NullExpr):
        result = f"{expr.field} IS {'NOT NULL' if expr.negated else 'NULL'}"
    elif isinstance(expr, LikeExpr):
        result = f"{expr.field} LIKE {_quote_sql(expr.pattern)}"
    elif isinstance(expr, BetweenExpr):
        result = f"{expr.field} BETWEEN {_sql_literal(expr.low)} AND {_sql_literal(expr.high)}"
    elif isinstance(expr, AndExpr):
        result = f"({to_geoservices_sql(expr.left)} AND {to_geoservices_sql(expr.right)})"
    elif isinstance(expr, OrExpr):
        result = f"({to_geoservices_sql(expr.left)} OR {to_geoservices_sql(expr.right)})"
    elif isinstance(expr, NotExpr):
        result = f"(NOT {to_geoservices_sql(expr.expr)})"
    elif isinstance(expr, IntersectsExpr):
        raise ValueError(
            "GeoServices SQL 'where' clauses cannot express spatial predicates; "
            "pass geometry/spatial_filter separately via to_grpc_filter() or Query.spatial."
        )
    else:
        raise TypeError(f"Unsupported filter expression: {type(expr).__name__}.")
    return result


def to_cql2_text(expr: FilterExpr) -> str:
    """Compile ``expr`` to an OGC CQL2-text filter expression."""
    if isinstance(expr, ComparisonExpr):
        result = f"{expr.field} {expr.op} {_cql2_literal(expr.value)}"
    elif isinstance(expr, InExpr):
        items = ", ".join(_cql2_literal(v) for v in expr.values)
        result = f"{expr.field} IN ({items})"
    elif isinstance(expr, NullExpr):
        result = f"{expr.field} IS {'NOT NULL' if expr.negated else 'NULL'}"
    elif isinstance(expr, LikeExpr):
        result = f"{expr.field} LIKE {_quote_sql(expr.pattern)}"
    elif isinstance(expr, BetweenExpr):
        result = f"{expr.field} BETWEEN {_cql2_literal(expr.low)} AND {_cql2_literal(expr.high)}"
    elif isinstance(expr, IntersectsExpr):
        result = f"S_INTERSECTS({expr.geometry_field}, {expr.wkt})"
    elif isinstance(expr, AndExpr):
        result = f"({to_cql2_text(expr.left)} AND {to_cql2_text(expr.right)})"
    elif isinstance(expr, OrExpr):
        result = f"({to_cql2_text(expr.left)} OR {to_cql2_text(expr.right)})"
    elif isinstance(expr, NotExpr):
        result = f"(NOT {to_cql2_text(expr.expr)})"
    else:
        raise TypeError(f"Unsupported filter expression: {type(expr).__name__}.")
    return result


def to_odata_filter(expr: FilterExpr) -> str:
    """Compile ``expr`` to an OData v4 ``$filter`` expression."""
    if isinstance(expr, ComparisonExpr):
        result = f"{expr.field} {_ODATA_OPS[expr.op]} {_odata_literal(expr.value)}"
    elif isinstance(expr, InExpr):
        items = ", ".join(_odata_literal(v) for v in expr.values)
        result = f"{expr.field} in ({items})"
    elif isinstance(expr, NullExpr):
        result = f"{expr.field} {'ne' if expr.negated else 'eq'} null"
    elif isinstance(expr, LikeExpr):
        result = _odata_like(expr)
    elif isinstance(expr, BetweenExpr):
        result = f"({expr.field} ge {_odata_literal(expr.low)} and {expr.field} le {_odata_literal(expr.high)})"
    elif isinstance(expr, IntersectsExpr):
        result = f"geo.intersects({expr.geometry_field}, geography'SRID=4326;{expr.wkt}')"
    elif isinstance(expr, AndExpr):
        result = f"({to_odata_filter(expr.left)} and {to_odata_filter(expr.right)})"
    elif isinstance(expr, OrExpr):
        result = f"({to_odata_filter(expr.left)} or {to_odata_filter(expr.right)})"
    elif isinstance(expr, NotExpr):
        result = f"(not {to_odata_filter(expr.expr)})"
    else:
        raise TypeError(f"Unsupported filter expression: {type(expr).__name__}.")
    return result


def _odata_like(expr: LikeExpr) -> str:
    pat = expr.pattern
    if "%" in pat.strip("%") or "_" in pat:
        raise ValueError(
            f"OData $filter cannot express arbitrary LIKE pattern {pat!r}; "
            "use prefix ('abc%'), suffix ('%abc'), or substring ('%abc%')."
        )
    inner = pat.strip("%")
    quoted = _quote_sql(inner)
    if pat.startswith("%") and pat.endswith("%"):
        return f"contains({expr.field}, {quoted})"
    if pat.endswith("%"):
        return f"startswith({expr.field}, {quoted})"
    if pat.startswith("%"):
        return f"endswith({expr.field}, {quoted})"
    return f"{expr.field} eq {quoted}"


def _split_and_spatial(expr: FilterExpr) -> tuple[FilterExpr | None, list[str]]:
    if isinstance(expr, IntersectsExpr):
        return (None, [expr.wkt])
    if isinstance(expr, AndExpr):
        left_expr, left_wkts = _split_and_spatial(expr.left)
        right_expr, right_wkts = _split_and_spatial(expr.right)
        wkts = left_wkts + right_wkts
        if left_expr is None:
            return (right_expr, wkts)
        if right_expr is None:
            return (left_expr, wkts)
        return (AndExpr(left_expr, right_expr), wkts)
    return (expr, [])


def to_grpc_filter(expr: FilterExpr) -> tuple[str | None, str | None]:
    """Compile ``expr`` into ``(where_sql, intersects_wkt)`` for gRPC queries."""
    sql_expr, wkts = _split_and_spatial(expr)
    if len(wkts) > 1:
        raise ValueError("gRPC filters support at most one spatial predicate; got multiple spatial filters.")
    where = to_geoservices_sql(sql_expr) if sql_expr is not None else None
    return (where, wkts[0] if wkts else None)


__all__ = [
    "AndExpr",
    "BetweenExpr",
    "ComparisonExpr",
    "FilterExpr",
    "InExpr",
    "IntersectsExpr",
    "LikeExpr",
    "NotExpr",
    "NullExpr",
    "OrExpr",
    "Scalar",
    "between",
    "eq",
    "ge",
    "gt",
    "intersects_bbox",
    "intersects_wkt",
    "is_in",
    "is_null",
    "le",
    "like",
    "lt",
    "ne",
    "not_null",
    "to_cql2_text",
    "to_geoservices_sql",
    "to_grpc_filter",
    "to_odata_filter",
]
