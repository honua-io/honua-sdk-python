"""Arrow IPC, GeoParquet, Polars, and DuckDB helpers for columnar feature queries.

This module requires the optional ``arrow`` or ``analytics`` extra::

    pip install 'honua-sdk[arrow]'
    pip install 'honua-sdk[analytics]'
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from .errors import HonuaError

if TYPE_CHECKING:
    import pyarrow as pa

_ARROW_INSTALL_MESSAGE = (
    "pyarrow is required for Arrow and Parquet query results. "
    "Install it with:  pip install 'honua-sdk[arrow]'"
)
_POLARS_INSTALL_MESSAGE = (
    "polars is required for Polars integration. "
    "Install it with:  pip install 'honua-sdk[analytics]'"
)
_DUCKDB_INSTALL_MESSAGE = (
    "duckdb is required for DuckDB integration. "
    "Install it with:  pip install 'honua-sdk[analytics]'"
)
_ARROW_FILE_MAGIC = b"ARROW1"


def ensure_pyarrow() -> Any:
    """Import and return :mod:`pyarrow`, raising a clear :class:`ImportError` if absent."""
    try:
        import pyarrow as pa
    except ImportError as exc:
        raise ImportError(_ARROW_INSTALL_MESSAGE) from exc
    return pa


def decode_arrow_ipc(data: bytes) -> "pa.Table":
    """Decode an Arrow IPC stream (or file) payload into a :class:`pyarrow.Table`.

    Honua FeatureServer ``f=arrow`` responses emit an Arrow IPC stream
    (``application/vnd.apache.arrow.stream``) carrying GeoArrow WKB extension
    metadata on the geometry column and GeoParquet ``geo`` schema metadata.
    Arrow IPC random-access files (starting with ``ARROW1``) are also accepted.
    """
    pa = ensure_pyarrow()
    try:
        import pyarrow.ipc as pa_ipc
    except ImportError as exc:
        raise ImportError(_ARROW_INSTALL_MESSAGE) from exc

    if not data:
        raise HonuaError("Server returned an empty Arrow IPC payload.")

    reader = pa.BufferReader(data)
    if data[: len(_ARROW_FILE_MAGIC)] == _ARROW_FILE_MAGIC:
        with pa_ipc.open_file(reader) as ipc_file:
            return ipc_file.read_all()
    with pa_ipc.open_stream(reader) as ipc_stream:
        return ipc_stream.read_all()


def decode_parquet(data: bytes) -> "pa.Table":
    """Decode a GeoParquet 1.1.0 / Parquet payload into a :class:`pyarrow.Table`."""
    pa = ensure_pyarrow()
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise ImportError(_ARROW_INSTALL_MESSAGE) from exc

    if not data:
        raise HonuaError("Server returned an empty GeoParquet payload.")

    return pq.read_table(pa.BufferReader(data))


def _encode_feature_geometry(feature: Any) -> tuple[Any, bool]:
    geo = getattr(feature, "__geo_interface__", None)
    if geo is None:
        return None, False
    try:
        import shapely
        from shapely.geometry import shape
    except ImportError:
        return json.dumps(geo, separators=(",", ":")), False
    return bytes(shapely.to_wkb(shape(geo))), True


def result_to_arrow(result: Any) -> "pa.Table":
    """Convert a canonical :class:`~honua_sdk.models.Result` into a :class:`pyarrow.Table`."""
    pa = ensure_pyarrow()
    features = tuple(getattr(result, "features", ()))
    if not features:
        return pa.table({})

    rows: list[dict[str, Any]] = []
    geometries: list[Any] = []
    used_wkb = False
    has_geometry = False
    for feature in features:
        props = getattr(feature, "properties", None)
        row = dict(props) if isinstance(props, Mapping) else {}
        feature_id = getattr(feature, "id", None)
        if feature_id is not None and "id" not in row:
            row["id"] = feature_id
        rows.append(row)
        geom_val, is_wkb = _encode_feature_geometry(feature)
        if geom_val is not None:
            has_geometry = True
            used_wkb = used_wkb or is_wkb
        geometries.append(geom_val)

    table = pa.Table.from_pylist(rows)
    if not has_geometry:
        return table
    geom_type = pa.binary() if used_wkb else pa.string()
    geom_meta = {b"ARROW:extension:name": b"geoarrow.wkb"} if used_wkb else None
    geom_field = pa.field("geometry", geom_type, metadata=geom_meta)
    return table.append_column(geom_field, pa.array(geometries, type=geom_type))


def arrow_to_polars(table: Any) -> Any:
    """Convert a :class:`pyarrow.Table` to a Polars ``DataFrame``."""
    try:
        import polars as pl
    except ImportError as exc:
        raise ImportError(_POLARS_INSTALL_MESSAGE) from exc
    return pl.from_arrow(table)


def arrow_to_duckdb(
    table: Any,
    *,
    connection: Any = None,
    table_name: str | None = None,
) -> Any:
    """Expose a :class:`pyarrow.Table` as a DuckDB relation (optionally registered by name)."""
    try:
        import duckdb
    except ImportError as exc:
        raise ImportError(_DUCKDB_INSTALL_MESSAGE) from exc

    target = connection if connection is not None else duckdb
    if table_name is not None:
        target.register(table_name, table)
        return target.table(table_name)
    return target.from_arrow(table)


__all__ = [
    "arrow_to_duckdb",
    "arrow_to_polars",
    "decode_arrow_ipc",
    "decode_parquet",
    "ensure_pyarrow",
    "result_to_arrow",
]
