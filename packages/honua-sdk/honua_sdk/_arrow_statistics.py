"""Turn the JSON answer to a columnar statistics query into a table."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from ._geoservices_query import requests_statistics
from ._json_pages import dict_rows
from ._responses import parse_json_response_body
from .arrow import encode_parquet, ensure_pyarrow

if TYPE_CHECKING:
    import httpx
    import pyarrow as pa

_INTEGER_FIELD_TYPES = frozenset(
    {"esriFieldTypeOID", "esriFieldTypeSmallInteger", "esriFieldTypeInteger", "esriFieldTypeBigInteger"}
)
_FLOAT_FIELD_TYPES = frozenset({"esriFieldTypeSingle", "esriFieldTypeDouble"})
_TEXT_FIELD_TYPES = frozenset({"esriFieldTypeString", "esriFieldTypeGUID", "esriFieldTypeGlobalID"})
_DATE_FIELD_TYPE = "esriFieldTypeDate"


def decode_columnar_response(
    response: "httpx.Response",
    decode: Callable[[bytes], "pa.Table"],
    extra_params: Mapping[str, Any] | None,
) -> "pa.Table":
    """Decode a columnar response; a server may answer a statistics query in JSON whatever format it was asked for."""
    if _is_json_statistics(response, extra_params):
        return statistics_table(parse_json_response_body(response))
    return decode(response.content)


def parquet_content(response: "httpx.Response", extra_params: Mapping[str, Any] | None) -> bytes:
    """Return a response as Parquet, which a server may have answered in JSON for a statistics query."""
    if _is_json_statistics(response, extra_params):
        return encode_parquet(statistics_table(parse_json_response_body(response)))
    return response.content


def _is_json_statistics(response: "httpx.Response", extra_params: Mapping[str, Any] | None) -> bool:
    return requests_statistics(extra_params) and "json" in response.headers.get("content-type", "").lower()


def statistics_table(feature_set: Mapping[str, Any]) -> "pa.Table":
    """Return the attribute rows of a feature set, typed by the fields it declares.

    Raises:
        HonuaError: The answer holds no list of features.
    """
    pa = ensure_pyarrow()
    rows = [feature.get("attributes") or {} for feature in dict_rows(feature_set, "features")]
    fields = dict_rows(feature_set, "fields") if feature_set.get("fields") is not None else []
    declared = {str(field["name"]): field.get("type") for field in fields if "name" in field}
    names = dict.fromkeys([*declared, *(name for row in rows for name in row)])
    return pa.table({name: _column(pa, [row.get(name) for row in rows], declared.get(name)) for name in names})


def _column(pa: Any, values: list[Any], field_type: str | None) -> Any:
    try:
        if field_type == _DATE_FIELD_TYPE:
            return _date_column(pa, values)
        if field_type in _FLOAT_FIELD_TYPES:
            return pa.array([None if value is None else float(value) for value in values], type=pa.float64())
        if field_type in _INTEGER_FIELD_TYPES:
            return _whole_number_column(pa, values)
        if field_type in _TEXT_FIELD_TYPES:
            return pa.array(values, type=pa.string())
    except (ValueError, TypeError):
        # The declared type describes the source field, which a statistic need not share.
        return pa.array(values)
    return pa.array(values)


def _date_column(pa: Any, values: list[Any]) -> Any:
    milliseconds = _whole_number_column(pa, values)
    if not pa.types.is_int64(milliseconds.type):
        return milliseconds
    return milliseconds.cast(pa.timestamp("ms", tz="UTC")).cast(pa.timestamp("us", tz="UTC"))


def _whole_number_column(pa: Any, values: list[Any]) -> Any:
    """Return an integer column, or the values as they came when they are text or all null.

    Servers declare booleans, sent as text, as integers too. A page without
    values cannot tell which it is, so it stays untyped and takes the type of
    the pages it is joined to.
    """
    column = pa.array(values)
    if pa.types.is_string(column.type) or (values and pa.types.is_null(column.type)):
        return column
    # A cast refuses a fraction, which building an integer array would cut off.
    return column.cast(pa.int64())


__all__ = ["decode_columnar_response", "parquet_content", "statistics_table"]
