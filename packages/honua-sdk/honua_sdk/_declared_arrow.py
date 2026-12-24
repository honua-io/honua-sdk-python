"""Arrow tables of streamed pages, all with the columns that the server declared."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from . import arrow
from ._geopandas_arrow import _available_geometry_column
from .models import QueryFeature, Result

if TYPE_CHECKING:
    import pyarrow as pa

_INTEGERS = frozenset({"INTEGER", "BIG_INTEGER", "DATE_TIME"})
_FLOATS = frozenset({"DOUBLE", "FLOAT"})
#: Room for 29 digits before the point and 28 after it, the most that the server sends.
_DECIMAL_DIGITS, _DECIMAL_SCALE = 57, 28


class DeclaredColumns:
    """Builds one table for each page of a read.

    The first page declares the fields. Every table has a column for each of
    them, of the same type, also when a page holds no value or no row.
    """

    def __init__(self) -> None:
        self._types: dict[str, str] | None = None
        self._object_id_field: str | None = None

    def table(self, page: Result[QueryFeature]) -> pa.Table:
        if self._types is None:
            self._types = {field["name"]: field["type"] for field in page.fields if field["type"] != "GEOMETRY"}
            self._object_id_field = page.raw.get("object_id_field_name")
        if not self._types:
            return arrow.result_to_arrow(page)
        return self._declared_table(page, self._types)

    def _declared_table(self, page: Result[QueryFeature], types: dict[str, str]) -> pa.Table:
        pa = arrow.ensure_pyarrow()
        columns = {
            name: _column([self._value(feature, name) for feature in page.features], type_name)
            for name, type_name in types.items()
        }
        received = dict.fromkeys(name for feature in page.features for name in feature.properties)
        for name in (name for name in received if name not in types):
            columns[name] = pa.array([feature.properties.get(name) for feature in page.features])
        if "id" not in columns:
            columns["id"] = pa.array([feature.id for feature in page.features], type=pa.int64())
        table = pa.table(columns)
        for field, geometry in _geometry_columns(page):
            table = table.append_column(field.with_name(_available_geometry_column(columns)), geometry)
        return table

    def _value(self, feature: QueryFeature, name: str) -> Any:
        """Return an attribute. The server states the object ID only as the ID of the feature."""
        return feature.properties.get(name, feature.id if name == self._object_id_field else None)


def _geometry_columns(page: Result[QueryFeature]) -> list[tuple[Any, Any]]:
    """Return the geometry column of *page*, if its query asked for one."""
    shapes = [replace(feature, id=None, properties={}) for feature in page.features]
    placeholder = QueryFeature(id=None, properties={}, geometry=None)
    table = arrow.result_to_arrow(replace(page, features=tuple(shapes) or (placeholder,)))[: len(shapes)]
    return list(zip(table.schema, table.columns, strict=True))


def _column(values: list[Any], type_name: str) -> Any:
    pa = arrow.ensure_pyarrow()
    if type_name == "JSON":
        return pa.array([None if value is None else json.dumps(value) for value in values], type=pa.string())
    try:
        return pa.array(values, type=_arrow_type(type_name))
    except (pa.ArrowInvalid, pa.ArrowTypeError, OverflowError):
        if _arrow_type(type_name) != pa.string():
            return pa.array(values)
    return pa.array([None if value is None else str(value) for value in values], type=pa.string())


def _arrow_type(type_name: str) -> Any:
    pa = arrow.ensure_pyarrow()
    if type_name in _INTEGERS:
        return pa.int64()
    if type_name in _FLOATS:
        return pa.float64()
    if type_name == "DECIMAL":
        return pa.decimal256(_DECIMAL_DIGITS, _DECIMAL_SCALE)
    return {"BOOLEAN": pa.bool_(), "BINARY": pa.binary()}.get(type_name, pa.string())
