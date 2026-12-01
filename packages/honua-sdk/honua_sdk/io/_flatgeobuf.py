"""Optional-dependency FlatGeobuf read/write helpers (``pyogrio`` or ``fiona``)."""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from honua_sdk.models import FeatureSet, QueryFeature, Result

from ._wkt import compute_extent, normalize_input_features

_FGB_INSTALL_HINT = (
    "FlatGeobuf I/O requires 'pyogrio' or 'fiona'. "
    "Install one with:  pip install pyogrio  (or pip install fiona)"
)


@dataclass(frozen=True, slots=True)
class FlatGeobufReadOptions:
    """Options controlling local FlatGeobuf reads."""

    bbox: tuple[float, float, float, float] | None = None
    columns: tuple[str, ...] | None = None
    max_features: int | None = None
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


def _read_fgb_fiona(fiona_mod: Any, path: Path, opts: FlatGeobufReadOptions) -> Result[QueryFeature]:
    features: list[QueryFeature] = []
    with fiona_mod.open(str(path), driver="FlatGeobuf") as src:
        records = src.filter(bbox=opts.bbox) if opts.bbox is not None else src
        for record in records:
            if opts.max_features is not None and len(features) >= opts.max_features:
                break
            props = dict(record.get("properties") or {})
            if opts.columns is not None:
                props = {k: v for k, v in props.items() if k in opts.columns}
            raw_geom = record.get("geometry")
            geom = dict(raw_geom) if isinstance(raw_geom, Mapping) else getattr(raw_geom, "__geo_interface__", None)
            features.append(
                QueryFeature(
                    id=record.get("id"),
                    properties=props,
                    geometry=dict(geom) if isinstance(geom, Mapping) else None,
                    protocol="local-flatgeobuf",
                    source=str(path),
                )
            )
        crs = getattr(src, "crs_wkt", None) or getattr(src, "crs", None)
    return Result(
        features=tuple(features),
        total_count=len(features),
        extent=compute_extent(feat.geometry for feat in features),
        protocol="local-flatgeobuf",
        source_id=str(path),
        raw={"format": "flatgeobuf", "backend": "fiona", "crs": crs},
    )


def _read_fgb_pyogrio(pyogrio_mod: Any, path: Path, opts: FlatGeobufReadOptions) -> Result[QueryFeature]:
    kwargs: dict[str, Any] = {}
    if opts.bbox is not None:
        kwargs["bbox"] = opts.bbox
    if opts.columns is not None:
        kwargs["columns"] = list(opts.columns)
    if opts.max_features is not None:
        kwargs["max_features"] = opts.max_features
    dataframe = pyogrio_mod.read_dataframe(str(path), **kwargs)
    features: list[QueryFeature] = []
    geom_col = getattr(dataframe, "_geometry_column_name", "geometry")
    for idx, row in dataframe.iterrows():
        raw_geom = row.get(geom_col, None)
        geo = getattr(raw_geom, "__geo_interface__", None) if raw_geom is not None else None
        props = {str(k): v for k, v in row.items() if k != geom_col}
        features.append(
            QueryFeature(
                id=idx,
                properties=props,
                geometry=dict(geo) if isinstance(geo, Mapping) else None,
                protocol="local-flatgeobuf",
                source=str(path),
            )
        )
    crs = str(getattr(dataframe, "crs", "")) or None
    return Result(
        features=tuple(features),
        total_count=len(features),
        extent=compute_extent(feat.geometry for feat in features),
        protocol="local-flatgeobuf",
        source_id=str(path),
        raw={"format": "flatgeobuf", "backend": "pyogrio", "crs": crs},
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
