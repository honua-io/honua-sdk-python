"""Join the pages of one columnar query into a single table."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, cast

from ._geopandas_arrow import (
    _GEOARROW_EXTENSION_METADATA_KEY,
    _GEOARROW_EXTENSION_NAME_KEY,
    _parse_json_metadata,
    _schema_metadata_str,
)
from .arrow import ensure_pyarrow
from .errors import HonuaError

if TYPE_CHECKING:
    import pyarrow as pa

_GEO_KEY = b"geo"
_PAGE_SPECIFIC_GEO_KEYS = frozenset({"geometry_types", "bbox"})


def join_pages(pages: Sequence["pa.Table"]) -> "pa.Table":
    """Return the rows of every page in order.

    A column that some pages leave out, or type as null because they hold no
    value for it, is null for the rows of those pages.

    Raises:
        HonuaError: Two pages give one column different types, or describe
            its geometry differently.
    """
    return _join(pages, promote_options="default")


def join_statistics_pages(pages: Sequence["pa.Table"]) -> "pa.Table":
    """Join pages like :func:`join_pages`, and hold integers of one page and fractions of another as floats.

    The types of statistics come from the values of each page.
    """
    return _join(pages, promote_options="permissive")


def _join(pages: Sequence["pa.Table"], *, promote_options: str) -> "pa.Table":
    with_rows = [page for page in pages if page.num_rows > 0] or list(pages[:1])
    if len(with_rows) == 1:
        return with_rows[0]
    pa = ensure_pyarrow()
    _check_geometry_descriptions(with_rows)
    try:
        table = pa.concat_tables(with_rows, promote_options=promote_options)
    except (pa.ArrowInvalid, pa.ArrowTypeError) as exc:
        raise HonuaError(f"The server changed the columns between pages of one query: {exc}") from exc
    geo_metadata = _joined_geo_metadata([_geo_metadata(page) for page in with_rows])
    if geo_metadata is None:
        return table
    return table.replace_schema_metadata({**(table.schema.metadata or {}), _GEO_KEY: json.dumps(geo_metadata).encode()})


def _geo_metadata(page: "pa.Table") -> Mapping[str, Any]:
    return _parse_json_metadata(_schema_metadata_str(page.schema.metadata, "geo")) or {}


def _geo_columns(geo_metadata: Mapping[str, Any]) -> Mapping[str, Mapping[str, Any]]:
    columns = geo_metadata.get("columns")
    if not isinstance(columns, Mapping):
        return {}
    return {name: column for name, column in columns.items() if isinstance(column, Mapping)}


def _geometry_descriptions(page: "pa.Table") -> dict[tuple[str, str], Any]:
    """What a page says about its geometry columns, apart from the rows it holds."""
    descriptions: dict[tuple[str, str], Any] = {}
    for field in page.schema:
        extension_name = _schema_metadata_str(field.metadata, _GEOARROW_EXTENSION_NAME_KEY)
        if extension_name is not None:
            extension = _parse_json_metadata(_schema_metadata_str(field.metadata, _GEOARROW_EXTENSION_METADATA_KEY))
            descriptions["extension", field.name] = (extension_name, extension)
    for name, column in _geo_columns(_geo_metadata(page)).items():
        descriptions["geo", name] = {key: value for key, value in column.items() if key not in _PAGE_SPECIFIC_GEO_KEYS}
    return descriptions


def _check_geometry_descriptions(pages: Sequence["pa.Table"]) -> None:
    known: dict[tuple[str, str], Any] = {}
    for page in pages:
        for key, description in _geometry_descriptions(page).items():
            if known.setdefault(key, description) != description:
                raise HonuaError(
                    f"The server changed the encoding or CRS of geometry column {key[1]!r} between pages of one query."
                )


def _joined_geo_metadata(page_metadata: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    described = [metadata for metadata in page_metadata if metadata]
    if not described:
        return None
    columns: dict[str, dict[str, Any]] = {}
    for metadata in described:
        for name, column in _geo_columns(metadata).items():
            joined = columns.setdefault(name, {**column})
            joined.pop("bbox", None)
            joined["geometry_types"] = _joined_geometry_types(joined, column)
    return {**described[0], "columns": columns}


def _joined_geometry_types(*columns: Mapping[str, Any]) -> list[str]:
    """Merge the listed types; an empty list means the types are unknown."""
    listed = [cast("list[str]", column.get("geometry_types") or []) for column in columns]
    return sorted({name for names in listed for name in names}) if all(listed) else []


__all__ = ["join_pages", "join_statistics_pages"]
