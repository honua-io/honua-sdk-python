"""Arrow IPC, GeoParquet, Polars, and DuckDB helpers for columnar feature queries.

This module requires the optional ``arrow`` or ``analytics`` extra::

    pip install 'honua-sdk[arrow]'
    pip install 'honua-sdk[analytics]'
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ._feature_reference import CoordinateSystem, coordinate_system
from ._geopandas_arrow import _available_geometry_column
from ._result_crs import _AUTHORITY_CODE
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
_PARQUET_NATIVE_LOGICAL_EXTENSIONS: dict[str, bytes] = {
    "GEOMETRY": b"parquet.geometry",
    "GEOGRAPHY": b"parquet.geography",
}


def _parquet_logical_extension_metadata(logical_type: Any) -> bytes:
    """Serialize Parquet-native ``GEOMETRY``/``GEOGRAPHY`` logical parameters to JSON."""
    to_json = getattr(logical_type, "to_json", None)
    if not callable(to_json):
        return b"{}"
    try:
        parsed = json.loads(to_json())
    except (TypeError, ValueError):
        return b"{}"
    if not isinstance(parsed, Mapping):
        return b"{}"
    meta: dict[str, Any] = {}
    crs = parsed.get("crs")
    if isinstance(crs, str) and crs.strip():
        meta["crs"] = crs
    algorithm = parsed.get("algorithm")
    if isinstance(algorithm, str) and algorithm.strip():
        meta["algorithm"] = algorithm
    return json.dumps(meta, separators=(",", ":")).encode("utf-8")


def _attach_parquet_native_geometry_metadata(table: Any, parquet_schema: Any) -> Any:
    """Propagate Parquet-native ``GEOMETRY``/``GEOGRAPHY`` logical types to Arrow field metadata."""
    native_fields: dict[str, tuple[bytes, bytes]] = {}
    for index in range(len(parquet_schema)):
        column = parquet_schema.column(index)
        logical_type = getattr(column, "logical_type", None)
        logical_name = getattr(logical_type, "type", None)
        ext_name = _PARQUET_NATIVE_LOGICAL_EXTENSIONS.get(str(logical_name).upper())
        if ext_name is not None:
            native_fields[str(column.name)] = (ext_name, _parquet_logical_extension_metadata(logical_type))
    if not native_fields:
        return table

    updated_fields: list[Any] = []
    changed = False
    for field in table.schema:
        native = native_fields.get(field.name)
        existing_meta = dict(field.metadata) if field.metadata else {}
        has_ext = b"ARROW:extension:name" in existing_meta or getattr(field.type, "extension_name", None) is not None
        if native is not None and not has_ext:
            ext_name, ext_meta = native
            existing_meta[b"ARROW:extension:name"] = ext_name
            existing_meta[b"ARROW:extension:metadata"] = ext_meta
            updated_fields.append(field.with_metadata(existing_meta))
            changed = True
        else:
            updated_fields.append(field)
    if not changed:
        return table
    pa = ensure_pyarrow()
    return table.cast(pa.schema(updated_fields, metadata=table.schema.metadata))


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
    pq = _pyarrow_parquet()

    if not data:
        raise HonuaError("Server returned an empty GeoParquet payload.")

    parquet_file = pq.ParquetFile(pa.BufferReader(data))
    table = parquet_file.read()
    return _attach_parquet_native_geometry_metadata(table, parquet_file.schema)


def encode_parquet(table: "pa.Table") -> bytes:
    """Return a :class:`pyarrow.Table` as the bytes of a Parquet file."""
    sink = ensure_pyarrow().BufferOutputStream()
    _pyarrow_parquet().write_table(table, sink)
    return bytes(sink.getvalue())


def _pyarrow_parquet() -> Any:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise ImportError(_ARROW_INSTALL_MESSAGE) from exc
    return pq


def _encode_feature_geometry(feature: Any, system: CoordinateSystem) -> tuple[Any, bool]:
    geo = getattr(feature, "__geo_interface__", None)
    if geo is None:
        return None, False
    geo = system.x_first(feature, geo)
    try:
        import shapely
        from shapely.geometry import shape
    except ImportError:
        return json.dumps(geo, separators=(",", ":")), False
    return bytes(shapely.to_wkb(shape(geo))), True


def _wkb_metadata(crs: str | None) -> dict[bytes, bytes]:
    metadata = {b"ARROW:extension:name": b"geoarrow.wkb"}
    if crs:
        crs_type = {"crs_type": "authority_code"} if _AUTHORITY_CODE.fullmatch(crs) else {}
        metadata[b"ARROW:extension:metadata"] = json.dumps({"crs": crs, **crs_type}).encode()
    return metadata


def _feature_row(feature: Any) -> dict[str, Any]:
    props = getattr(feature, "properties", None)
    row = dict(props) if isinstance(props, Mapping) else {}
    feature_id = getattr(feature, "id", None)
    if feature_id is not None:
        row.setdefault("id", feature_id)
    return row


_VERIFICATION_METADATA_KEY = b"honua.verification"


def _with_verification_metadata(table: "pa.Table", result: Any) -> "pa.Table":
    """Attach ``ReadVerification`` fields to Arrow schema metadata when present."""
    verification = getattr(result, "verification", None)
    if verification is None:
        return table
    payload = {
        "expected": verification.expected,
        "received": verification.received,
        "duplicates": verification.duplicates,
        "changed_during_read": verification.changed_during_read,
        "complete": verification.complete,
    }
    metadata = dict(table.schema.metadata or {})
    metadata[_VERIFICATION_METADATA_KEY] = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return table.replace_schema_metadata(metadata)


def result_to_arrow(result: Any) -> "pa.Table":
    """Convert a canonical :class:`~honua_sdk.models.Result` into a :class:`pyarrow.Table`."""
    pa = ensure_pyarrow()
    features = tuple(getattr(result, "features", ()))
    if not features:
        return _with_verification_metadata(pa.table({}), result)

    rows = [_feature_row(feature) for feature in features]
    # PyArrow infers column names from the first record alone. Later features
    # can supply optional attributes, including an ID absent on the first row.
    for row in rows:
        for key in row:
            rows[0].setdefault(key, None)

    # Empty dicts infer a zero-row table. Keep one row per geometry even
    # when a projection omits every attribute and the feature ID.
    table = pa.Table.from_pylist(rows) if rows[0] else pa.table({"_row": pa.nulls(len(rows))}).drop_columns(["_row"])
    system = coordinate_system(result)
    geometries = [_encode_feature_geometry(feature, system) for feature in features]
    has_geometry = any(value is not None for value, _ in geometries)
    if not has_geometry and not getattr(getattr(result, "query", None), "include_geometry", False):
        return _with_verification_metadata(table, result)
    used_wkb = not has_geometry or any(wkb for _, wkb in geometries)
    geom_type = pa.binary() if used_wkb else pa.string()
    geom_meta = _wkb_metadata(system.crs) if used_wkb else None
    geom_field = pa.field(_available_geometry_column(rows[0]), geom_type, metadata=geom_meta)
    return _with_verification_metadata(
        table.append_column(geom_field, pa.array([value for value, _ in geometries], type=geom_type)),
        result,
    )


def _polars_storage(table: Any) -> Any:
    """Expose WKB as binary in Polars without modifying the caller's Arrow table."""
    for index, field in enumerate(getattr(table, "schema", ())):
        metadata = dict(field.metadata or {})
        if metadata.get(b"ARROW:extension:name") in {b"geoarrow.wkb", b"ogc.wkb"}:
            metadata.pop(b"ARROW:extension:name")
            metadata.pop(b"ARROW:extension:metadata", None)
            table = table.set_column(index, field.with_metadata(metadata), table.column(index))
    return table


def arrow_to_polars(table: Any) -> Any:
    """Convert a :class:`pyarrow.Table` to a Polars ``DataFrame``."""
    try:
        import polars as pl
    except ImportError as exc:
        raise ImportError(_POLARS_INSTALL_MESSAGE) from exc
    return pl.from_arrow(_polars_storage(table))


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
