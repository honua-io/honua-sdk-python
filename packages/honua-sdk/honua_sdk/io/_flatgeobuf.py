"""Optional-dependency FlatGeobuf read/write helpers (``pyogrio`` or ``fiona``)."""

from __future__ import annotations

import importlib
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from honua_sdk._geopandas_arrow import _available_geometry_column
from honua_sdk._result_crs import is_registered
from honua_sdk.errors import HonuaError
from honua_sdk.models import FeatureSet, QueryFeature, Result

from ._file_query import FileQueryOptions, multi_polygon, select_rows
from ._flatgeobuf_columns import Column, ColumnKind, native_value, typed_column
from ._located import XYFeatures, file_reference, with_reference, xy_features
from ._wkt import compute_extent

_FGB_INSTALL_HINT = (
    "FlatGeobuf I/O requires 'pyogrio' or 'fiona'. "
    "Install one with:  pip install pyogrio  (or pip install fiona)"
)


#: Every integer up to this one has a floating-point number of its own.
_LARGEST_EXACT_FLOAT = 2**53
_FLAT_POSITION_LENGTH = 2
_SHAPES = "geometry"


@dataclass(frozen=True, slots=True)
class FlatGeobufReadOptions(FileQueryOptions):
    """Options controlling local FlatGeobuf reads."""

    backend: Literal["auto", "pyogrio", "fiona"] = "auto"


@dataclass(frozen=True, slots=True)
class FlatGeobufWriteOptions:
    """Options controlling local FlatGeobuf writes.

    ``crs`` names the coordinate system of the features. Without it, the file gets the
    one that the features state, and none when that is unknown. ``spatial_index`` has no
    effect when a feature has no geometry, because FlatGeobuf cannot index such a file.
    """

    crs: str | None = None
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
        crs = getattr(src, "crs_wkt", None) or None
    return _result(features, path, {"format": "flatgeobuf", "backend": "fiona", "crs": crs})


def _feature_from_record(record: Any, path: Path, time_fields: Sequence[str]) -> QueryFeature:
    properties = dict(record.get("properties") or {})
    for name in time_fields:
        if isinstance(properties.get(name), str):
            properties[name] = datetime.fromisoformat(properties[name])
    raw_geometry = record.get("geometry")
    raw_geometry = getattr(raw_geometry, "__geo_interface__", raw_geometry)
    return QueryFeature(
        id=int(record["id"]),
        properties=properties,
        geometry=dict(raw_geometry) if isinstance(raw_geometry, Mapping) else None,
        protocol="local-flatgeobuf",
        source=str(path),
    )


def _read_fgb_pyogrio(pyogrio_mod: Any, path: Path, opts: FlatGeobufReadOptions) -> Result[QueryFeature]:
    kwargs = {"fid_as_index": True, **(_area_filter(opts) if opts.boxes else {})}
    if "mask" in kwargs:
        kwargs["mask"] = importlib.import_module("shapely.geometry").shape(kwargs["mask"])
    if opts.columns is not None and not opts.needs_every_row:
        kwargs["columns"] = list(opts.columns)
    if opts.max_features is not None and not opts.needs_every_row:
        kwargs["max_features"] = opts.max_features
    file = _PyogrioFile(pyogrio_mod, path, _column_kinds(pyogrio_mod, path))
    frame = pyogrio_mod.read_dataframe(str(path), **kwargs)
    crs = getattr(frame, "crs", None)
    raw = {"format": "flatgeobuf", "backend": "pyogrio", "crs": None if crs is None else str(crs)}
    shapes = frame[_SHAPES] if _SHAPES in frame.columns else [None] * len(frame.index)
    return _result(select_rows(file.features(file.exact_attributes(frame), shapes), opts), path, raw)


@dataclass(frozen=True, slots=True)
class _PyogrioFile:
    """A file and the type that it gives each column."""

    pyogrio: Any
    path: Path
    kinds: Mapping[str, str]

    def exact_attributes(self, frame: Any) -> Any:
        """Return the attributes of the rows of *frame*, read again when it lost some of their values.

        pyogrio rounds large integers in a column with a null, which Arrow does not. It also puts the
        shapes in place of an attribute called geometry.
        """
        has_arrow = _import_optional("pyarrow") is not None
        is_complete = _SHAPES not in self.kinds and not (has_arrow and _has_rounded_integers(frame, self.kinds))
        if is_complete or not len(frame.index):
            return frame
        exact = {"use_arrow": True, "arrow_to_pandas_kwargs": {"integer_object_nulls": True}} if has_arrow else {}
        # GDAL can ignore an area or crash on a missing shape in such a read, so it covers every row and no shape.
        columns = [name for name in self.kinds if name == _SHAPES or name in frame.columns]
        options = {"columns": columns, "read_geometry": False, "fid_as_index": True, **exact}
        return self.pyogrio.read_dataframe(str(self.path), **options).loc[frame.index]

    def features(self, attributes: Any, shapes: Iterable[Any]) -> Iterator[QueryFeature]:
        columns = {
            str(name): [_stored_value(value, self.kinds.get(name, "")) for value in column]
            for name, column in attributes.items()
            if name != _SHAPES or name in self.kinds
        }
        for position, (feature_id, shape) in enumerate(zip(attributes.index, shapes, strict=True)):
            geometry = getattr(shape, "__geo_interface__", None)
            yield QueryFeature(
                id=int(feature_id),
                properties={name: values[position] for name, values in columns.items()},
                geometry=dict(geometry) if isinstance(geometry, Mapping) else None,
                protocol="local-flatgeobuf",
                source=str(self.path),
            )


def _column_kinds(pyogrio_mod: Any, path: Path) -> dict[str, str]:
    """Return the type that the file gives each column, which pandas changes when a value is missing."""
    info = pyogrio_mod.read_info(str(path))
    return {name: str(kind) for name, kind in zip(info["fields"], info["dtypes"], strict=True)}


def _has_rounded_integers(dataframe: Any, kinds: Mapping[str, str]) -> bool:
    """Whether an integer column of the file, which holds a null, was read as floats that lost digits."""
    return any(
        kinds.get(name, "").startswith("int")
        and any(isinstance(value, float) and abs(value) >= _LARGEST_EXACT_FLOAT for value in column)
        for name, column in dataframe.items()
    )


def _stored_value(value: Any, kind: str) -> Any:
    value = native_value(value)
    if isinstance(value, float) and kind.startswith(("int", "bool")):
        return bool(value) if kind == "bool" else int(value)
    return value


def _result(features: tuple[QueryFeature, ...], path: Path, raw: dict[str, Any]) -> Result[QueryFeature]:
    reference = file_reference(raw["crs"])
    return Result(
        features=with_reference(features, reference),
        total_count=len(features),
        extent=compute_extent(feature.geometry for feature in features),
        protocol="local-flatgeobuf",
        source_id=str(path),
        raw={**raw, "spatialReference": reference},
    )


def _fiona_schema(features: Sequence[QueryFeature], columns: Mapping[str, Column]) -> dict[str, Any]:
    properties = {name: column.kind for name, column in columns.items()}
    return {"geometry": _fiona_geometry_type(features), "properties": properties}


def _fiona_geometry_type(features: Sequence[QueryFeature]) -> str:
    """Return the type of all geometries, or the unknown one when there are several."""
    types = {_geometry_type(feature.geometry) for feature in features if feature.geometry}
    _refuse_lost_heights(types)
    return types.pop() if len(types) == 1 else "Unknown"


def _geometry_type(geometry: Mapping[str, Any]) -> str:
    has_heights = len(_first_position(geometry)) > _FLAT_POSITION_LENGTH
    return f"3D {geometry['type']}" if has_heights else str(geometry["type"])


def _refuse_lost_heights(types: Collection[str]) -> None:
    if len(types) > 1 and any(name.startswith("3D ") for name in types):
        raise ValueError("FlatGeobuf keeps the heights of geometries only when all have the same type and a height.")


def _first_position(geometry: Mapping[str, Any]) -> Sequence[float]:
    """Return the first position of *geometry*, or nothing when it is empty."""
    members = geometry.get("geometries")
    positions = _positions(geometry["coordinates"]) if members is None else map(_first_position, members)
    return next(filter(None, positions), ())


def _positions(coordinates: Sequence[Any]) -> Iterator[Sequence[float]]:
    if len(coordinates) and isinstance(coordinates[0], list | tuple):
        for part in coordinates:
            yield from _positions(part)
    else:
        yield coordinates


def _storable_features(features: Iterable[QueryFeature]) -> list[QueryFeature]:
    """Return *features* with no geometry in place of an empty one, which is how FlatGeobuf stores it."""
    return [
        replace(feature, geometry=None) if feature.geometry and not _first_position(feature.geometry) else feature
        for feature in features
    ]


def _layer_options(features: Sequence[QueryFeature], opts: FlatGeobufWriteOptions) -> dict[str, str]:
    is_indexed = opts.spatial_index and all(feature.geometry for feature in features)
    return {"SPATIAL_INDEX": "YES" if is_indexed else "NO"}


def _write_fgb_fiona(source: XYFeatures, path: Path, opts: FlatGeobufWriteOptions) -> None:
    _, fiona_mod = _select_fgb_backend("fiona")
    columns = _typed_columns(source.features)
    schema = _fiona_schema(source.features, columns)
    layer_opts = _layer_options(source.features, opts)
    with fiona_mod.open(str(path), "w", driver="FlatGeobuf", crs=source.crs, schema=schema, **layer_opts) as dst:
        for position, feature in enumerate(source.features):
            properties = {name: column.values[position] for name, column in columns.items()}
            dst.write({"geometry": feature.geometry, "properties": properties})


def _pyogrio_can_name(crs: str | None) -> bool:
    """Whether *crs* has a form that pyogrio hands to GDAL: a code of EPSG, or WKT 1, which lacks newer systems."""
    pyproj = _import_optional("pyproj")
    if crs is None or pyproj is None:
        return True
    system = pyproj.CRS.from_user_input(crs)
    try:
        return bool(system.to_epsg() or system.to_wkt("WKT1_GDAL"))
    except pyproj.exceptions.CRSError:
        return False


def _writing_backend(requested: Literal["auto", "pyogrio", "fiona"], crs: str | None) -> str:
    """Return a backend that can label the file with *crs*."""
    if crs is not None and not is_registered(crs):
        raise HonuaError(
            f"pyproj does not know the coordinate system {crs[:80]!r}. Name it with FlatGeobufWriteOptions(crs=...)."
        )
    name, _ = _select_fgb_backend(requested)
    if name == "fiona" or _pyogrio_can_name(crs):
        return name
    if requested == "auto" and _import_optional("fiona") is not None:
        return "fiona"
    raise HonuaError(f"pyogrio cannot write the coordinate system {str(crs)[:80]!r}. Use the fiona backend.")


def _typed_columns(features: Sequence[QueryFeature]) -> dict[str, Column]:
    return {
        name: typed_column(feature.properties.get(name) for feature in features)
        for name in _collect_property_columns(features)
    }


#: The pandas types that hold a missing value without changing the others.
_NULLABLE_DTYPES: Mapping[ColumnKind, str] = {"bool": "boolean", "int": "Int64", "float": "Float64"}


def _write_fgb_pyogrio(source: XYFeatures, path: Path, opts: FlatGeobufWriteOptions) -> None:
    _, pyogrio_mod = _select_fgb_backend("pyogrio")
    geopandas = _import_optional("geopandas")
    if geopandas is None:
        raise ImportError(
            "Writing FlatGeobuf via pyogrio requires 'geopandas' (or install 'fiona'). "
            "Install with:  pip install honua-sdk[geopandas] pyogrio"
        )
    # Unlike fiona, geopandas stores polygons and multipolygons together as multipolygons.
    _refuse_lost_heights({_geometry_type(f.geometry).replace("Multi", "") for f in source.features if f.geometry})
    pandas = importlib.import_module("pandas")
    columns = _typed_columns(source.features)
    has_bytes = any(column.kind == "bytes" for column in columns.values())
    if has_bytes and _import_optional("pyarrow") is None:
        raise ImportError("Writing bytes via pyogrio requires 'pyarrow'. Install with:  pip install honua-sdk[arrow]")
    frame = pandas.DataFrame({
        name: pandas.Series(column.values, dtype=_NULLABLE_DTYPES.get(column.kind))
        for name, column in columns.items()
    }, index=range(len(source.features)))
    shape = importlib.import_module("shapely.geometry").shape
    geometry_name = _available_geometry_column(frame.columns)
    frame[geometry_name] = [shape(feature.geometry) if feature.geometry else None for feature in source.features]
    pyogrio_mod.write_dataframe(
        geopandas.GeoDataFrame(frame, geometry=geometry_name, crs=source.crs),
        str(path),
        driver="FlatGeobuf",
        layer_options=_layer_options(source.features, opts),
        use_arrow=has_bytes,
    )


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
    """Write Honua features or a GeoJSON ``FeatureCollection`` to a local FlatGeobuf file.

    The file gets the coordinate system that the features state. Features in different
    systems raise :class:`ValueError`. A column whose values fit no single number type
    without a change is written as text, and so are times with parts of a millisecond.
    An empty geometry is written as a missing one. :class:`ValueError` is also raised when
    the file would lose the heights of geometries of several types.
    """
    opts = options or FlatGeobufWriteOptions()
    source = xy_features(features, crs=opts.crs)
    source = replace(source, features=_storable_features(source.features))
    backend_name = _writing_backend(opts.backend, source.crs)
    write = _write_fgb_fiona if backend_name == "fiona" else _write_fgb_pyogrio
    write(source, Path(path), opts)
    return len(source.features)


__all__ = [
    "FlatGeobufReadOptions",
    "FlatGeobufWriteOptions",
    "read_flatgeobuf",
    "write_flatgeobuf",
]
