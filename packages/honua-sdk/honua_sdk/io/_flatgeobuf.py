"""Optional-dependency FlatGeobuf read/write helpers (``pyogrio`` or ``fiona``)."""

from __future__ import annotations

import importlib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from honua_sdk.models import FeatureSet, QueryFeature, Result

from ._file_query import FileQueryOptions, multi_polygon, select_rows
from ._wkt import compute_extent, normalize_input_features

_FGB_INSTALL_HINT = (
    "FlatGeobuf I/O requires 'pyogrio' or 'fiona'. "
    "Install one with:  pip install pyogrio  (or pip install fiona)"
)


#: Every integer up to this one has a floating-point number of its own.
_LARGEST_EXACT_FLOAT = 2**53


@dataclass(frozen=True, slots=True)
class FlatGeobufReadOptions(FileQueryOptions):
    """Options controlling local FlatGeobuf reads."""

    backend: Literal["auto", "pyogrio", "fiona"] = "auto"


@dataclass(frozen=True, slots=True)
class FlatGeobufWriteOptions:
    """Options controlling local FlatGeobuf writes."""

    crs: str = "EPSG:4326"
    spatial_index: bool = True
    backend: Literal["auto", "pyogrio", "fiona"] = "auto"


def _import_optional(module_name: str) -> Any | None:
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


def _select_fgb_backend(requested: Literal["auto", "pyogrio", "fiona"]) -> tuple[str, Any]:
    if requested in ("pyogrio", "fiona"):
        mod = _import_optional(requested)
        if mod is None:
            raise ImportError(_FGB_INSTALL_HINT)
        return (requested, mod)
    for name in ("pyogrio", "fiona"):
        mod = _import_optional(name)
        if mod is not None:
            return (name, mod)
    raise ImportError(_FGB_INSTALL_HINT)


def _collect_property_columns(features: Sequence[QueryFeature]) -> list[str]:
    columns: list[str] = []
    seen: set[str] = set()
    for feat in features:
        for key in feat.properties:
            if key not in seen:
                seen.add(key)
                columns.append(key)
    return columns


def _area_filter(opts: FlatGeobufReadOptions) -> dict[str, Any]:
    if len(opts.boxes) == 1:
        return {"bbox": opts.boxes[0]}
    return {"mask": multi_polygon(opts.boxes)}


def _read_fgb_fiona(fiona_mod: Any, path: Path, opts: FlatGeobufReadOptions) -> Result[QueryFeature]:
    with fiona_mod.open(str(path), driver="FlatGeobuf") as src:
        records = src.filter(**_area_filter(opts)) if opts.boxes else src
        time_fields = [name for name, kind in src.schema["properties"].items() if kind == "datetime"]
        features = select_rows((_feature_from_record(record, path, time_fields) for record in records), opts)
        crs = getattr(src, "crs_wkt", None) or getattr(src, "crs", None)
    return _result(features, path, {"format": "flatgeobuf", "backend": "fiona", "crs": crs})


def _feature_from_record(record: Any, path: Path, time_fields: Sequence[str]) -> QueryFeature:
    properties = dict(record.get("properties") or {})
    for name in time_fields:
        if isinstance(properties.get(name), str):
            properties[name] = datetime.fromisoformat(properties[name])
    raw_geometry = record.get("geometry")
    raw_geometry = getattr(raw_geometry, "__geo_interface__", raw_geometry)
    return QueryFeature(
        id=record.get("id"),
        properties=properties,
        geometry=dict(raw_geometry) if isinstance(raw_geometry, Mapping) else None,
        protocol="local-flatgeobuf",
        source=str(path),
    )


def _read_fgb_pyogrio(pyogrio_mod: Any, path: Path, opts: FlatGeobufReadOptions) -> Result[QueryFeature]:
    kwargs = _area_filter(opts) if opts.boxes else {}
    if "mask" in kwargs:
        kwargs["mask"] = importlib.import_module("shapely.geometry").shape(kwargs["mask"])
    if opts.columns is not None and not opts.needs_every_row:
        kwargs["columns"] = list(opts.columns)
    if opts.max_features is not None and not opts.needs_every_row:
        kwargs["max_features"] = opts.max_features
    dataframe = pyogrio_mod.read_dataframe(str(path), **kwargs)
    if _import_optional("pyarrow") is not None and _has_rounded_integers(pyogrio_mod, path, dataframe):
        dataframe = pyogrio_mod.read_dataframe(
            str(path), use_arrow=True, arrow_to_pandas_kwargs={"integer_object_nulls": True}, **kwargs
        )
    features = select_rows(_features_from_dataframe(dataframe, path), opts)
    crs = str(getattr(dataframe, "crs", "")) or None
    return _result(features, path, {"format": "flatgeobuf", "backend": "pyogrio", "crs": crs})


def _has_rounded_integers(pyogrio_mod: Any, path: Path, dataframe: Any) -> bool:
    """Whether an integer column of the file, which holds a null, was read as floats that lost digits.

    Arrow keeps the digits. It is not the first choice because it cannot read an empty selection of an indexed file.
    """
    large = {
        str(name)
        for name, kind in getattr(dataframe, "dtypes", {}).items()
        if kind == "float64" and (dataframe[name].abs() >= _LARGEST_EXACT_FLOAT).any()
    }
    if not large:
        return False
    info = pyogrio_mod.read_info(str(path))
    kinds = dict(zip(info["fields"], info["dtypes"], strict=True))
    return any(str(kinds.get(name, "")).startswith("int") for name in large)


def _features_from_dataframe(dataframe: Any, path: Path) -> Iterator[QueryFeature]:
    geometry_column = getattr(dataframe, "_geometry_column_name", "geometry")
    for index, row in dataframe.iterrows():
        geometry = getattr(row.get(geometry_column, None), "__geo_interface__", None)
        yield QueryFeature(
            id=index,
            properties={str(name): value for name, value in row.items() if name != geometry_column},
            geometry=dict(geometry) if isinstance(geometry, Mapping) else None,
            protocol="local-flatgeobuf",
            source=str(path),
        )


def _result(features: tuple[QueryFeature, ...], path: Path, raw: dict[str, Any]) -> Result[QueryFeature]:
    return Result(
        features=features,
        total_count=len(features),
        extent=compute_extent(feature.geometry for feature in features),
        protocol="local-flatgeobuf",
        source_id=str(path),
        raw=raw,
    )


def _infer_fiona_schema(features: Sequence[QueryFeature]) -> dict[str, Any]:
    geom_type = "Unknown"
    for feat in features:
        if feat.geometry and feat.geometry.get("type"):
            geom_type = str(feat.geometry["type"])
            break
    prop_types: dict[str, str] = {}
    for col in _collect_property_columns(features):
        sample = next((feat.properties.get(col) for feat in features if feat.properties.get(col) is not None), None)
        if isinstance(sample, bool):
            prop_types[col] = "bool"
        elif isinstance(sample, int):
            prop_types[col] = "int"
        elif isinstance(sample, float):
            prop_types[col] = "float"
        elif isinstance(sample, datetime):
            prop_types[col] = "datetime"
        else:
            prop_types[col] = "str"
    return {"geometry": geom_type, "properties": prop_types}


def _write_fgb_fiona(features: Sequence[QueryFeature], path: Path, opts: FlatGeobufWriteOptions) -> int:
    _, fiona_mod = _select_fgb_backend("fiona")
    schema = _infer_fiona_schema(features)
    layer_opts = {"SPATIAL_INDEX": "YES" if opts.spatial_index else "NO"}
    with fiona_mod.open(str(path), "w", driver="FlatGeobuf", crs=opts.crs, schema=schema, **layer_opts) as dst:
        for feat in features:
            dst.write({"geometry": feat.geometry, "properties": dict(feat.properties)})
    return len(features)


def _write_fgb_pyogrio(features: Sequence[QueryFeature], path: Path, opts: FlatGeobufWriteOptions) -> int:
    _, pyogrio_mod = _select_fgb_backend("pyogrio")
    geopandas = _import_optional("geopandas")
    if geopandas is None:
        raise ImportError(
            "Writing FlatGeobuf via pyogrio requires 'geopandas' (or install 'fiona'). "
            "Install with:  pip install honua-sdk[geopandas] pyogrio"
        )
    fc_features = [
        {"type": "Feature", "id": feat.id, "properties": dict(feat.properties), "geometry": feat.geometry}
        for feat in features
    ]
    gdf = geopandas.GeoDataFrame.from_features(fc_features, crs=opts.crs)
    pyogrio_mod.write_dataframe(
        gdf,
        str(path),
        driver="FlatGeobuf",
        layer_options={"SPATIAL_INDEX": "YES" if opts.spatial_index else "NO"},
    )
    return len(features)


def read_flatgeobuf(
    path: str | Path,
    *,
    options: FlatGeobufReadOptions | None = None,
) -> Result[QueryFeature]:
    """Read a local FlatGeobuf (``.fgb``) file into a Honua :class:`Result`."""
    opts = options or FlatGeobufReadOptions()
    resolved = Path(path)
    backend_name, backend_mod = _select_fgb_backend(opts.backend)
    if backend_name == "fiona":
        return _read_fgb_fiona(backend_mod, resolved, opts)
    return _read_fgb_pyogrio(backend_mod, resolved, opts)


def write_flatgeobuf(
    features: Result[Any] | FeatureSet | Sequence[Any] | Mapping[str, Any],
    path: str | Path,
    *,
    options: FlatGeobufWriteOptions | None = None,
) -> int:
    """Write Honua features or a GeoJSON ``FeatureCollection`` to a local FlatGeobuf file."""
    opts = options or FlatGeobufWriteOptions()
    normalized = normalize_input_features(features)
    resolved = Path(path)
    backend_name, _ = _select_fgb_backend(opts.backend)
    if backend_name == "fiona":
        return _write_fgb_fiona(normalized, resolved, opts)
    return _write_fgb_pyogrio(normalized, resolved, opts)


__all__ = [
    "FlatGeobufReadOptions",
    "FlatGeobufWriteOptions",
    "read_flatgeobuf",
    "write_flatgeobuf",
]
