"""Read a GeoParquet file with ``pyarrow`` and ``shapely``."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from honua_sdk._geopandas_arrow import geoparquet_crs, geoparquet_geometries
from honua_sdk.arrow import decode_parquet
from honua_sdk.models import QueryFeature, Result

from ._file_query import FileQueryOptions, multi_polygon, select_rows
from ._flatgeobuf import _import_optional
from ._located import file_reference, with_reference
from ._wkt import compute_extent

_PROTOCOL = "local-geoparquet"


@dataclass(frozen=True, slots=True)
class GeoParquetReadOptions(FileQueryOptions):
    """Options controlling GeoParquet reads."""


def _shapely() -> Any:
    shapely = _import_optional("shapely")
    if shapely is None:
        raise ImportError(
            "Reading GeoParquet needs 'pyarrow' and 'shapely'. "
            "Install them with:  pip install 'honua-sdk[arrow,geometry]'"
        )
    return shapely


def _rows(table: Any, source: str, options: FileQueryOptions) -> Iterator[QueryFeature]:
    shapely = _shapely()
    geometry_column, geometries = geoparquet_geometries(table)
    if geometry_column is not None:
        table = table.drop_columns([geometry_column])
    window = shapely.geometry.shape(multi_polygon(options.boxes)) if options.boxes else None
    for position, properties in enumerate(table.to_pylist()):
        geometry = geometries[position] if geometries else None
        if window is not None and (geometry is None or not geometry.intersects(window)):
            continue
        yield QueryFeature(
            id=position,
            properties=properties,
            geometry=None if geometry is None else dict(shapely.geometry.mapping(geometry)),
            protocol=_PROTOCOL,
            source=source,
        )


def read_geoparquet(
    source: str | Path | bytes,
    *,
    options: GeoParquetReadOptions | None = None,
) -> Result[QueryFeature]:
    """Read a GeoParquet file, or the bytes of one, into a Honua :class:`Result`.

    The bytes that ``client.query_parquet(..., as_table=False)`` returns are such a file.
    """
    opts = options or GeoParquetReadOptions()
    name = "geoparquet" if isinstance(source, bytes) else str(source)
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    table = decode_parquet(data)
    crs = geoparquet_crs(table)
    reference = file_reference(crs)
    features = with_reference(select_rows(_rows(table, name, opts), opts), reference)
    return Result(
        features=features,
        total_count=len(features),
        extent=compute_extent(feature.geometry for feature in features),
        protocol=_PROTOCOL,
        source_id=name,
        raw={"format": "geoparquet", "crs": crs, "spatialReference": reference},
    )


__all__ = ["GeoParquetReadOptions", "read_geoparquet"]
