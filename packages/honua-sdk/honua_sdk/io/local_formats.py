"""Local geospatial CSV and FlatGeobuf I/O helpers returning Honua ``Result`` models."""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TextIO

from honua_sdk._result_crs import _crs_for_typed, is_registered
from honua_sdk.geometry import _require_pyproj
from honua_sdk.models import FeatureSet, QueryFeature, Result

from ._flatgeobuf import (
    FlatGeobufReadOptions,
    FlatGeobufWriteOptions,
    _collect_property_columns,
    read_flatgeobuf,
    write_flatgeobuf,
)
from ._located import XYFeatures, file_reference, with_reference, xy_features
from ._wkt import compute_extent, ewkt_srid, geojson_to_wkt, wkt_to_geojson

_LATITUDE_NAMES = ("lat", "latitude")
_LONGITUDE_NAMES = ("lon", "lng", "longitude")
_LAT_CANDIDATES = (*_LATITUDE_NAMES, "y")
_LON_CANDIDATES = (*_LONGITUDE_NAMES, "x")
_WKT_CANDIDATES = ("wkt", "geom", "geometry", "the_geom")
_MIN_POINT_COORDS = 2


@dataclass(frozen=True, slots=True)
class CsvReadOptions:
    """Options controlling geospatial CSV parsing.

    ``crs`` names the coordinate system of the file. Without it, the ``SRID=`` prefix of an
    EWKT column counts, and columns called latitude and longitude are EPSG:4326. The system
    of any other column is unknown.
    """

    lat_column: str | None = None
    lon_column: str | None = None
    wkt_column: str | None = None
    id_column: str | None = None
    delimiter: str = ","
    encoding: str = "utf-8-sig"
    crs: str | None = None


@dataclass(frozen=True, slots=True)
class CsvWriteOptions:
    """Options controlling geospatial CSV serialization."""

    geometry_mode: Literal["wkt", "latlon", "none"] = "wkt"
    lat_column: str = "latitude"
    lon_column: str = "longitude"
    wkt_column: str = "wkt"
    delimiter: str = ","
    encoding: str = "utf-8"


@dataclass(frozen=True, slots=True)
class _CsvGeomColumns:
    wkt_col: str | None = None
    lat_col: str | None = None
    lon_col: str | None = None

    @property
    def names(self) -> set[str]:
        return {col for col in (self.wkt_col, self.lat_col, self.lon_col) if col is not None}

    @property
    def name_latitude_and_longitude(self) -> bool:
        return _is_named(self.lat_col, _LATITUDE_NAMES) and _is_named(self.lon_col, _LONGITUDE_NAMES)


def _is_named(column: str | None, names: tuple[str, ...]) -> bool:
    return column is not None and column.strip().lower() in names


def _match_column(headers: Sequence[str], explicit: str | None, candidates: tuple[str, ...]) -> str | None:
    if explicit is not None:
        if explicit not in headers:
            raise ValueError(f"Column {explicit!r} was not found in CSV headers {list(headers)!r}.")
        return explicit
    by_lower = {name.strip().lower(): name for name in headers}
    for candidate in candidates:
        if candidate in by_lower:
            return by_lower[candidate]
    return None


def _resolve_csv_geometry_columns(headers: Sequence[str], opts: CsvReadOptions) -> _CsvGeomColumns:
    wkt_col = _match_column(headers, opts.wkt_column, _WKT_CANDIDATES)
    if wkt_col is not None and opts.lat_column is None and opts.lon_column is None:
        return _CsvGeomColumns(wkt_col=wkt_col)
    lat_col = _match_column(headers, opts.lat_column, _LAT_CANDIDATES)
    lon_col = _match_column(headers, opts.lon_column, _LON_CANDIDATES)
    if (lat_col is None) != (lon_col is None) and (opts.lat_column is not None or opts.lon_column is not None):
        raise ValueError("Both lat_column and lon_column must be present for point CSV geometry.")
    if lat_col is None or lon_col is None:
        return _CsvGeomColumns(wkt_col=wkt_col)
    return _CsvGeomColumns(
        wkt_col=wkt_col if opts.wkt_column is not None else None,
        lat_col=lat_col,
        lon_col=lon_col,
    )


def _parse_csv_row_geometry(row: Mapping[str, str | None], cols: _CsvGeomColumns) -> dict[str, Any] | None:
    if cols.wkt_col is not None:
        raw_wkt = (row.get(cols.wkt_col) or "").strip()
        return wkt_to_geojson(raw_wkt) if raw_wkt else None
    if cols.lat_col is not None and cols.lon_col is not None:
        raw_lat = (row.get(cols.lat_col) or "").strip()
        raw_lon = (row.get(cols.lon_col) or "").strip()
        if not raw_lat or not raw_lon:
            return None
        return {"type": "Point", "coordinates": [float(raw_lon), float(raw_lat)]}
    return None


def _csv_crs(columns: _CsvGeomColumns, srids: set[int | None], opts: CsvReadOptions) -> str | None:
    if opts.crs is not None:
        return opts.crs
    if len(srids) > 1:
        raise ValueError(f"The rows of the CSV file state different SRIDs: {sorted(srid or 0 for srid in srids)}.")
    srid = next(iter(srids), None)
    if srid is not None:
        return _crs_for_typed(srid)
    return "EPSG:4326" if columns.name_latitude_and_longitude else None


def _read_csv_stream(stream: TextIO, source_id: str, opts: CsvReadOptions) -> Result[QueryFeature]:
    reader = csv.DictReader(stream, delimiter=opts.delimiter)
    headers = list(reader.fieldnames or ())
    geom_cols = _resolve_csv_geometry_columns(headers, opts)
    id_col = _match_column(headers, opts.id_column, ()) if opts.id_column is not None else None
    excluded = geom_cols.names

    features: list[QueryFeature] = []
    srids: set[int | None] = set()
    for index, row in enumerate(reader, start=1):
        geom = _parse_csv_row_geometry(row, geom_cols)
        if geom is not None and geom_cols.wkt_col is not None:
            srids.add(ewkt_srid(row[geom_cols.wkt_col] or ""))
        props = {key: val for key, val in row.items() if key is not None and key not in excluded}
        feat_id: str | int = row[id_col] if id_col is not None and row.get(id_col) not in (None, "") else index
        features.append(
            QueryFeature(
                id=feat_id,
                properties=props,
                geometry=geom,
                protocol="local-csv",
                source=source_id,
            )
        )

    fields = tuple({"name": col, "type": "string"} for col in headers if col not in excluded)
    extent = compute_extent(feat.geometry for feat in features)
    crs = _csv_crs(geom_cols, srids, opts)
    reference = file_reference(crs)
    return Result(
        features=with_reference(features, reference),
        total_count=len(features),
        fields=fields,
        extent=extent,
        protocol="local-csv",
        source_id=source_id,
        raw={"format": "csv", "crs": crs, "spatialReference": reference},
    )


def read_csv_features(
    source: str | Path | TextIO,
    *,
    options: CsvReadOptions | None = None,
) -> Result[QueryFeature]:
    """Read a local CSV file or text stream with lat/lon or WKT geometry into a :class:`Result`."""
    opts = options or CsvReadOptions()
    if isinstance(source, str | Path):
        path = Path(source)
        with path.open("r", encoding=opts.encoding, newline="") as handle:
            return _read_csv_stream(handle, str(path), opts)
    return _read_csv_stream(source, "<stream>", opts)


def _csv_output_columns(prop_cols: Sequence[str], opts: CsvWriteOptions) -> list[str]:
    prop_set = set(prop_cols)
    if opts.geometry_mode == "wkt":
        geom_cols = [opts.wkt_column]
    elif opts.geometry_mode == "latlon":
        if opts.lon_column == opts.lat_column:
            raise ValueError(f"lat_column and lon_column must be distinct (both are {opts.lat_column!r}).")
        geom_cols = [opts.lon_column, opts.lat_column]
    else:
        geom_cols = []
    collisions = [col for col in geom_cols if col in prop_set]
    if collisions:
        raise ValueError(
            f"Output geometry column(s) {collisions!r} collide with existing feature properties. "
            "Configure non-colliding column names via CsvWriteOptions."
        )
    return [*prop_cols, *geom_cols]


def _write_csv_stream(features: Sequence[QueryFeature], stream: TextIO, opts: CsvWriteOptions) -> int:
    prop_cols = _collect_property_columns(features)
    fieldnames = _csv_output_columns(prop_cols, opts)

    writer = csv.DictWriter(stream, fieldnames=fieldnames, delimiter=opts.delimiter)
    writer.writeheader()
    for feat in features:
        row: dict[str, Any] = {col: feat.properties.get(col, "") for col in prop_cols}
        if opts.geometry_mode == "wkt":
            row[opts.wkt_column] = geojson_to_wkt(feat.geometry)
        elif opts.geometry_mode == "latlon":
            is_point = feat.geometry is not None and feat.geometry.get("type") == "Point"
            coords = feat.geometry.get("coordinates") if is_point and feat.geometry is not None else None
            if isinstance(coords, Sequence) and len(coords) >= _MIN_POINT_COORDS:
                row[opts.lon_column] = coords[0]
                row[opts.lat_column] = coords[1]
            else:
                row[opts.lon_column] = ""
                row[opts.lat_column] = ""
        writer.writerow(row)
    return len(features)


def _require_truthful_column_names(source: XYFeatures, opts: CsvWriteOptions) -> None:
    columns = _CsvGeomColumns(lat_col=opts.lat_column, lon_col=opts.lon_column)
    if opts.geometry_mode != "latlon" or not columns.name_latitude_and_longitude:
        return
    if source.crs == "EPSG:4326" or not any(feature.geometry for feature in source.features):
        return
    system = _require_pyproj().CRS.from_user_input(source.crs) if source.crs and is_registered(source.crs) else None
    if system is None or not system.is_geographic:
        raise ValueError(
            f"The features are in {(source.crs or 'an unknown system')[:80]}, which is not latitude and longitude."
            " Reproject them, or name the columns for what they hold, such as"
            " CsvWriteOptions(lat_column='y', lon_column='x')."
        )


def write_csv_features(
    features: Result[Any] | FeatureSet | Sequence[Any] | Mapping[str, Any],
    target: str | Path | TextIO,
    *,
    options: CsvWriteOptions | None = None,
) -> int:
    """Write Honua features or a GeoJSON ``FeatureCollection`` to a CSV file or text stream.

    A CSV file cannot state a coordinate system. The coordinates are x, y in the system of
    the features. Projected coordinates in columns called latitude and longitude raise
    :class:`ValueError`.
    """
    opts = options or CsvWriteOptions()
    source = xy_features(features)
    _require_truthful_column_names(source, opts)
    normalized = source.features
    # Validate column collisions before opening or truncating the target path.
    _csv_output_columns(_collect_property_columns(normalized), opts)
    if isinstance(target, str | Path):
        path = Path(target)
        with path.open("w", encoding=opts.encoding, newline="") as handle:
            return _write_csv_stream(normalized, handle, opts)
    return _write_csv_stream(normalized, target, opts)


__all__ = [
    "CsvReadOptions",
    "CsvWriteOptions",
    "FlatGeobufReadOptions",
    "FlatGeobufWriteOptions",
    "read_csv_features",
    "read_flatgeobuf",
    "write_csv_features",
    "write_flatgeobuf",
]
