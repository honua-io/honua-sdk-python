"""Turn the JSON answer to a columnar statistics query into a table."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from ._endpoints import parse_json_response_body
from ._json_pages import dict_rows
from .arrow import ensure_pyarrow
from .errors import HonuaError

if TYPE_CHECKING:
    import httpx
    import pyarrow as pa

_INTEGER_FIELD_TYPES = frozenset(
    {"esriFieldTypeOID", "esriFieldTypeSmallInteger", "esriFieldTypeInteger", "esriFieldTypeBigInteger"}
)
_FLOAT_FIELD_TYPES = frozenset({"esriFieldTypeSingle", "esriFieldTypeDouble"})
_TEXT_FIELD_TYPES = frozenset({"esriFieldTypeString", "esriFieldTypeGUID", "esriFieldTypeGlobalID"})
_DATE_FIELD_TYPE = "esriFieldTypeDate"


def requests_statistics(extra_params: Mapping[str, Any] | None) -> bool:
    return "outStatistics" in (extra_params or {})


def statistics_order(extra_params: Mapping[str, Any]) -> str:
    """Return an order that is the same for every page: the caller's own, then the group fields it leaves out.

    A server need not keep unordered groups in one sequence between two
    requests, so pages of them can overlap and miss others.
    """
    terms, group_fields = (
        [term.strip() for term in str(extra_params.get(name) or "").split(",") if term.strip()]
        for name in ("orderByFields", "groupByFieldsForStatistics")
    )
    ordered = {term.split()[0].casefold() for term in terms}
    return ",".join([*terms, *(field for field in group_fields if field.casefold() not in ordered)])


def decode_columnar_response(
    response: "httpx.Response",
    decode: Callable[[bytes], "pa.Table"],
    extra_params: Mapping[str, Any] | None,
) -> "pa.Table":
    """Decode a columnar response; a server may answer a statistics query in JSON whatever format it was asked for."""
    if requests_statistics(extra_params) and "json" in response.headers.get("content-type", "").lower():
        return statistics_table(parse_json_response_body(response))
    return decode(response.content)


def statistics_table(feature_set: Mapping[str, Any]) -> "pa.Table":
    """Return the attribute rows of a feature set, typed by the fields it declares.

    Raises:
        HonuaError: The answer holds no list of features.
    """
    pa = ensure_pyarrow()
    if not isinstance(feature_set.get("features"), list):
        raise HonuaError("The server answered a statistics query with JSON that holds no features.")
    rows = [feature.get("attributes") or {} for feature in dict_rows(feature_set, "features")]
    declared = {str(field["name"]): field.get("type") for field in dict_rows(feature_set, "fields") if "name" in field}
    names = dict.fromkeys([*declared, *(name for row in rows for name in row)])
    return pa.table({name: _column(pa, [row.get(name) for row in rows], declared.get(name)) for name in names})


def _column(pa: Any, values: list[Any], field_type: str | None) -> Any:
    try:
        if field_type == _DATE_FIELD_TYPE:
            milliseconds = pa.array(values).cast(pa.int64())
            return milliseconds.cast(pa.timestamp("ms", tz="UTC")).cast(pa.timestamp("us", tz="UTC"))
        if field_type in _FLOAT_FIELD_TYPES:
            return pa.array([None if value is None else float(value) for value in values], type=pa.float64())
        if field_type in _INTEGER_FIELD_TYPES:
            return _integer_column(pa, values)
        if field_type in _TEXT_FIELD_TYPES:
            return pa.array(values, type=pa.string())
    except (ValueError, TypeError):
        # The declared type describes the source field, which a statistic need not share.
        return pa.array(values)
    return pa.array(values)


def _integer_column(pa: Any, values: list[Any]) -> Any:
    """Leave a column without values untyped: servers declare booleans, sent as text, as integers too."""
    has_only_nulls = bool(values) and all(value is None for value in values)
    column = pa.array(values)
    # A cast refuses a fraction, which building an integer array would cut off.
    return column if has_only_nulls else column.cast(pa.int64())


__all__ = ["decode_columnar_response", "requests_statistics", "statistics_order", "statistics_table"]
