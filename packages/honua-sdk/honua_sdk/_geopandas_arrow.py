"""GeoArrow and GeoParquet conversion helpers backing ``honua_sdk.geopandas``."""

from __future__ import annotations

import json
from collections.abc import Container, Mapping
from typing import TYPE_CHECKING, Any

from ._result_crs import _GEOJSON_DEFAULT_CRS, _crs_for_typed

if TYPE_CHECKING:
    import geopandas as gpd

_GEOARROW_EXTENSION_NAME_KEY = "ARROW:extension:name"
_GEOARROW_EXTENSION_METADATA_KEY = "ARROW:extension:metadata"
_GEOARROW_PREFIX = "geoarrow."
_PARQUET_NATIVE_GEOMETRY_EXTENSIONS = frozenset(
    {
        "parquet.geometry",
        "parquet.geography",
        "arrow.parquet.geometry",
        "arrow.parquet.geography",
    }
)
_PARQUET_MAGIC = b"PAR1"


def _field_extension_name(field: Any) -> str | None:
    ext_name = _schema_metadata_str(field.metadata, _GEOARROW_EXTENSION_NAME_KEY)
    if ext_name:
        return ext_name
    type_ext = getattr(getattr(field, "type", None), "extension_name", None)
    return type_ext if isinstance(type_ext, str) and type_ext else None


def _is_geoarrow_extension(ext_name: str | None) -> bool:
    return bool(ext_name and (ext_name.startswith(_GEOARROW_PREFIX) or ext_name == "ogc.wkb"))


def _is_parquet_native_geometry_extension(ext_name: str | None) -> bool:
    return bool(ext_name and ext_name in _PARQUET_NATIVE_GEOMETRY_EXTENSIONS)


def _is_geometry_extension(ext_name: str | None) -> bool:
    return _is_geoarrow_extension(ext_name) or _is_parquet_native_geometry_extension(ext_name)


def _field_extension_metadata(field: Any) -> Mapping[str, Any] | None:
    parsed = _parse_json_metadata(_schema_metadata_str(field.metadata, _GEOARROW_EXTENSION_METADATA_KEY))
    if parsed is not None:
        return parsed
    serializer = getattr(getattr(field, "type", None), "__arrow_ext_serialize__", None)
    if callable(serializer):
        try:
            raw = serializer()
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return None
        if isinstance(raw, bytes):
            try:
                return _parse_json_metadata(raw.decode("utf-8"))
            except UnicodeDecodeError:
                return None
    return None


def _schema_metadata_str(metadata: Mapping[Any, Any] | None, key: str) -> str | None:
    if not metadata:
        return None
    raw = metadata.get(key.encode("utf-8"))
    if raw is None:
        raw = metadata.get(key)
    if isinstance(raw, bytes):
        return raw.decode("utf-8")
    return raw if isinstance(raw, str) else None


def _parse_json_metadata(raw: str | None) -> Mapping[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, Mapping) else None


def _crs_id_fallback(raw_crs: Mapping[str, Any]) -> str | None:
    crs_id = raw_crs.get("id")
    if not isinstance(crs_id, Mapping):
        return None
    authority = crs_id.get("authority")
    code = crs_id.get("code")
    return f"{authority}:{code}" if authority and code is not None else None


def _crs_from_str(raw_crs: str) -> Any:
    text = raw_crs.strip()
    if not text:
        return None
    if text.startswith("{"):
        parsed = _parse_json_metadata(text)
        if parsed is not None:
            return _crs_from_projjson_or_value(parsed)
    try:
        from pyproj import CRS

        return CRS.from_user_input(text)
    except (ImportError, RuntimeError, TypeError, ValueError):
        return _crs_for_typed(text)


def _crs_from_projjson_or_value(raw_crs: Any) -> Any:
    if raw_crs is None:
        return None
    if isinstance(raw_crs, Mapping):
        try:
            from pyproj import CRS

            return CRS.from_json_dict(dict(raw_crs))
        except (ImportError, RuntimeError, TypeError, ValueError):
            return _crs_id_fallback(raw_crs)
    if isinstance(raw_crs, str):
        return _crs_from_str(raw_crs)
    if isinstance(raw_crs, int):
        return _crs_for_typed(raw_crs)
    return raw_crs


def _available_geometry_column(columns: Container[str]) -> str:
    """Choose a geometry name without overwriting a feature attribute."""
    name = "geometry"
    suffix = 0
    while name in columns:
        suffix += 1
        name = f"geometry_{suffix}"
    return name


def _resolve_arrow_geometry_column(
    table: Any,
    geometry_column: str | None,
    geo_meta: Mapping[str, Any] | None,
) -> str | None:
    column_names = list(table.column_names)
    if geometry_column is not None:
        if geometry_column not in column_names:
            raise ValueError(
                f"Geometry column {geometry_column!r} not found in Arrow table columns {column_names!r}."
            )
        return geometry_column

    for field in table.schema:
        if _is_geometry_extension(_field_extension_name(field)):
            return str(field.name)

    primary = geo_meta.get("primary_column") if geo_meta is not None else None
    if isinstance(primary, str) and primary in column_names:
        return primary
    return "geometry" if "geometry" in column_names else None


def _crs_from_geoparquet_meta(geo_meta: Mapping[str, Any] | None, geom_col: str) -> Any:
    if geo_meta is None:
        return None
    columns = geo_meta.get("columns")
    col_meta = columns.get(geom_col) if isinstance(columns, Mapping) else None
    if not isinstance(col_meta, Mapping):
        return None
    if "crs" in col_meta:
        return _crs_from_projjson_or_value(col_meta["crs"])
    # GeoParquet 1.1.0: omitting "crs" means OGC:CRS84 (WGS84 lon/lat).
    return _GEOJSON_DEFAULT_CRS


def _resolve_arrow_crs(
    table: Any,
    geom_col: str | None,
    geo_meta: Mapping[str, Any] | None,
) -> Any:
    if geom_col is None:
        return None
    field = table.schema.field(geom_col)
    ext_name = _field_extension_name(field)
    ext_meta = _field_extension_metadata(field)
    if ext_meta is not None and "crs" in ext_meta:
        raw_crs = ext_meta["crs"]
        if raw_crs is None:
            return None
        if not (isinstance(raw_crs, str) and not raw_crs.strip()):
            return _crs_from_projjson_or_value(raw_crs)
    if geo_meta is not None:
        return _crs_from_geoparquet_meta(geo_meta, geom_col)
    if _is_parquet_native_geometry_extension(ext_name):
        return _GEOJSON_DEFAULT_CRS
    return None


def _nullable_integer_dtype(dtype: Any) -> Any:
    """Prevent nullable 64-bit identifiers from taking a lossy float64 detour."""
    import pandas as pd
    import pyarrow as pa

    if pa.types.is_int64(dtype):
        return pd.Int64Dtype()
    if pa.types.is_uint64(dtype):
        return pd.UInt64Dtype()
    return None


def _try_geopandas_from_arrow(table: Any) -> gpd.GeoDataFrame | None:
    import geopandas as gpd

    from_arrow = getattr(gpd.GeoDataFrame, "from_arrow", None)
    if not callable(from_arrow):
        return None
    try:
        return from_arrow(table, to_pandas_kwargs={"types_mapper": _nullable_integer_dtype})
    except (AttributeError, ImportError, NotImplementedError, RuntimeError, TypeError, ValueError):
        return None


def _column_to_wkb_values(column: Any) -> list[Any]:
    values: list[Any] = []
    chunks = getattr(column, "chunks", None)
    iterable = chunks if chunks is not None else (column,)
    for chunk in iterable:
        storage = getattr(chunk, "storage", chunk)
        for value in storage.to_pylist():
            values.append(bytes(value) if isinstance(value, (bytearray, memoryview)) else value)
    return values


def _decode_wkb_column(column: Any, extension_name: str | None) -> list[Any]:
    import shapely

    target = column
    if extension_name and extension_name.startswith(_GEOARROW_PREFIX) and extension_name != "geoarrow.wkb":
        try:
            import geoarrow.pyarrow as ga

            target = ga.as_wkb(column)
        except (AttributeError, ImportError, NotImplementedError, TypeError, ValueError):
            pass

    raw_values = _column_to_wkb_values(target)
    return list(shapely.from_wkb(raw_values)) if raw_values else []


def geoparquet_geometries(table: Any) -> tuple[str | None, list[Any]]:
    """Return the name of the geometry column of a GeoParquet table and its decoded geometries."""
    geo_meta = _parse_json_metadata(_schema_metadata_str(table.schema.metadata, "geo"))
    name = _resolve_arrow_geometry_column(table, None, geo_meta)
    if name is None:
        return None, []
    extension = _schema_metadata_str(table.schema.field(name).metadata, _GEOARROW_EXTENSION_NAME_KEY)
    return name, _decode_wkb_column(table.column(name), extension)


def geoparquet_crs(table: Any) -> Any:
    """Return the reference system of the geometry column of a GeoParquet table, or ``None`` when it states none."""
    geo_meta = _parse_json_metadata(_schema_metadata_str(table.schema.metadata, "geo"))
    return _resolve_arrow_crs(table, _resolve_arrow_geometry_column(table, None, geo_meta), geo_meta)


def arrow_to_geodataframe(
    table: Any,
    *,
    geometry_column: str | None = None,
    crs: Any = None,
) -> gpd.GeoDataFrame:
    """Convert a :class:`pyarrow.Table` with GeoArrow/GeoParquet geometry to a GeoDataFrame.

    Prefers :meth:`geopandas.GeoDataFrame.from_arrow` (and ``geoarrow-pyarrow``
    when available for non-WKB GeoArrow encodings), falling back to vectorized
    Shapely WKB decoding with CRS metadata resolved from GeoArrow/Parquet-native
    field extension metadata or GeoParquet ``geo`` schema metadata.
    """
    from .geopandas import _ensure_deps

    _ensure_deps()
    import geopandas as gpd
    import pandas as pd

    geo_meta = _parse_json_metadata(_schema_metadata_str(table.schema.metadata, "geo"))
    geom_col = _resolve_arrow_geometry_column(table, geometry_column, geo_meta)
    explicit_crs = _crs_from_projjson_or_value(crs) if crs is not None else None
    resolved_crs = explicit_crs if crs is not None else _resolve_arrow_crs(table, geom_col, geo_meta)

    if geom_col is None:
        return gpd.GeoDataFrame(table.to_pandas(types_mapper=_nullable_integer_dtype))

    ext_name = _field_extension_name(table.schema.field(geom_col))
    if _is_geoarrow_extension(ext_name):
        gdf = _try_geopandas_from_arrow(table)
        if gdf is not None:
            if geometry_column is not None and gdf.geometry.name != geometry_column:
                gdf = gdf.set_geometry(geometry_column)
            if explicit_crs is not None:
                return gdf.set_crs(explicit_crs, allow_override=True)
            if gdf.crs is None and resolved_crs is not None:
                return gdf.set_crs(resolved_crs)
            return gdf

    geometries = _decode_wkb_column(table.column(geom_col), ext_name)
    non_geom_table = table.drop_columns([geom_col])
    frame = (
        non_geom_table.to_pandas(types_mapper=_nullable_integer_dtype)
        if non_geom_table.num_columns > 0
        else pd.DataFrame(index=range(len(geometries)))
    )
    frame[geom_col] = geometries
    gdf = gpd.GeoDataFrame(frame, geometry=geom_col)
    return gdf.set_crs(resolved_crs) if resolved_crs is not None else gdf


def parquet_to_geodataframe(
    data: Any,
    *,
    geometry_column: str | None = None,
    crs: Any = None,
) -> gpd.GeoDataFrame:
    """Convert GeoParquet ``bytes`` or a decoded :class:`pyarrow.Table` to a GeoDataFrame."""
    from .geopandas import _ensure_deps

    _ensure_deps()
    if isinstance(data, (bytes, bytearray, memoryview)):
        from .arrow import decode_parquet

        table = decode_parquet(bytes(data))
    else:
        table = data
    return arrow_to_geodataframe(table, geometry_column=geometry_column, crs=crs)


def _to_geodataframe_arrow(data: Any, crs: Any) -> gpd.GeoDataFrame:
    if isinstance(data, (bytes, bytearray, memoryview)):
        from .arrow import decode_arrow_ipc

        return arrow_to_geodataframe(decode_arrow_ipc(bytes(data)), crs=crs)
    raw = getattr(data, "raw", None)
    if isinstance(raw, Mapping) and "arrow_table" in raw:
        return arrow_to_geodataframe(raw["arrow_table"], crs=crs)
    return arrow_to_geodataframe(data, crs=crs)


def _to_geodataframe_auto(data: Any, crs: Any) -> gpd.GeoDataFrame:
    from .geopandas import (
        features_to_geodataframe,
        ogc_features_to_geodataframe,
        result_to_geodataframe,
    )

    if isinstance(data, (bytes, bytearray, memoryview)):
        raw_bytes = bytes(data)
        if raw_bytes[: len(_PARQUET_MAGIC)] == _PARQUET_MAGIC:
            return parquet_to_geodataframe(raw_bytes, crs=crs)
        from .arrow import decode_arrow_ipc

        return arrow_to_geodataframe(decode_arrow_ipc(raw_bytes), crs=crs)
    if hasattr(data, "schema") and hasattr(data, "to_pandas"):
        return arrow_to_geodataframe(data, crs=crs)
    if isinstance(data, Mapping):
        if data.get("type") == "FeatureCollection":
            return ogc_features_to_geodataframe(dict(data), crs=crs)
        return features_to_geodataframe(dict(data), crs=crs)
    if hasattr(data, "features"):
        return result_to_geodataframe(data, crs=crs)
    raise TypeError(f"Cannot convert object of type {type(data).__name__} to a GeoDataFrame.")


def to_geodataframe(
    data: Any,
    *,
    source: str = "auto",
    crs: Any = None,
) -> gpd.GeoDataFrame:
    """Convert a Honua query payload into a GeoPandas ``GeoDataFrame``.

    Supports an explicit ``source="arrow"`` fast path for GeoArrow
    :class:`pyarrow.Table` or Arrow IPC ``bytes`` payloads, ``source="parquet"``
    for GeoParquet ``bytes``/tables, as well as GeoServices JSON (``"features"``),
    GeoJSON (``"geojson"``), and :class:`~honua_sdk.models.Result` (``"result"``).
    """
    from .geopandas import (
        _ensure_deps,
        features_to_geodataframe,
        ogc_features_to_geodataframe,
        result_to_geodataframe,
    )

    _ensure_deps()
    mode = source.strip().lower()
    if mode == "auto":
        return _to_geodataframe_auto(data, crs)
    if mode == "arrow":
        return _to_geodataframe_arrow(data, crs)
    if mode == "parquet":
        return parquet_to_geodataframe(data, crs=crs)
    if mode == "result":
        return result_to_geodataframe(data, crs=crs)
    if mode in {"features", "geojson"}:
        converter = ogc_features_to_geodataframe if mode == "geojson" else features_to_geodataframe
        return converter(data, crs=crs)
    raise ValueError(
        f"Unsupported GeoDataFrame source {source!r}. "
        "Expected one of: 'auto', 'arrow', 'parquet', 'result', 'features', 'geojson'."
    )
