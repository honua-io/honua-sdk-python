"""NumPy structured-array bridges (``da.FeatureClassToNumPyArray`` & ``da.TableToNumPyArray``).

Materializes features or table rows into a structured ``numpy.ndarray`` using
the same ``Source`` facade and ``LayerAlias`` resolution that backs
:class:`~honua_gp.da.SearchCursor`. ``numpy`` is imported lazily so the base
``honua-gp`` package keeps its lean core dependency set; install the ``numpy``
extra (``pip install honua-gp[numpy]``) to call these functions.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from honua_sdk.errors import HonuaError

from ._audit import _shape_of, record_call
from ._compat import anchor_for
from ._dispatch import raise_unsupported
from ._errors import ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError, HonuaGpUnsupportedError
from ._geojson import geometry_to_geojson
from ._projector_helpers import bind_named_args
from ._session import get_session

_FC_QUALIFIED = "da.FeatureClassToNumPyArray"
_TABLE_QUALIFIED = "da.TableToNumPyArray"
_FC_PARAMS: tuple[str, ...] = (
    "in_table", "field_names", "where_clause", "spatial_reference",
    "explode_to_points", "skip_nulls", "null_value",
)
_TABLE_PARAMS: tuple[str, ...] = ("in_table", "field_names", "where_clause", "skip_nulls", "null_value")
_EXPLODE_ARG_INDEX = 4
_XY_DIM = 2
_SUPPORTED_SHAPE_TOKENS = frozenset({"SHAPE@", "SHAPE@JSON", "SHAPE@X", "SHAPE@Y", "SHAPE@XY"})
_FLOAT_SCHEMA_TYPES = frozenset({"esriFieldTypeDouble", "esriFieldTypeSingle"})
_INT_SCHEMA_TYPES = frozenset({
    "esriFieldTypeOID", "esriFieldTypeInteger", "esriFieldTypeSmallInteger", "esriFieldTypeBigInteger",
})
_STR_SCHEMA_TYPES = frozenset({
    "esriFieldTypeString", "esriFieldTypeGUID", "esriFieldTypeGlobalID",
    "esriFieldTypeDate", "esriFieldTypeDateOnly", "esriFieldTypeTimeOnly", "esriFieldTypeTimestampOffset",
})
_BACKEND_ERRORS = (HonuaError, RuntimeError, ValueError, TypeError, KeyError, OSError)


@dataclass(frozen=True)
class _ExportSpec:
    qualified: str
    in_table: str
    field_names: tuple[str, ...]
    where_clause: str | None
    spatial_reference: Any
    skip_nulls: bool
    null_value: Any
    allow_geometry: bool


def _require_numpy(qualified: str) -> Any:
    try:
        import numpy as np
    except ImportError as exc:
        raise HonuaGpConfigurationError(
            f"{qualified} requires optional dependency 'numpy'; "
            "install with `pip install honua-gp[numpy]` or `pip install numpy`."
        ) from exc
    return np


def _normalize_fields(
    raw_fields: Any, *, qualified: str, allowed_shape_tokens: frozenset[str]
) -> tuple[str, ...]:
    if isinstance(raw_fields, str):
        items = [raw_fields]
    elif isinstance(raw_fields, Sequence) and not isinstance(raw_fields, (bytes, bytearray)):
        items = [str(item) for item in raw_fields]
    else:
        raise HonuaGpConfigurationError(
            f"{qualified} field_names must be a field name or sequence of field names; got {raw_fields!r}."
        )
    cleaned = [name.strip() for name in items if isinstance(name, str) and name.strip()]
    if not cleaned:
        raise HonuaGpConfigurationError(f"{qualified} requires at least one field name.")
    if len(set(cleaned)) != len(cleaned):
        raise HonuaGpConfigurationError(f"{qualified} field_names contains duplicate field names: {cleaned!r}.")
    for name in cleaned:
        upper = name.upper()
        if not upper.startswith("SHAPE@"):
            continue
        if not allowed_shape_tokens:
            raise HonuaGpConfigurationError(
                f"{qualified} does not support geometry token {name!r}; use da.FeatureClassToNumPyArray."
            )
        if upper not in allowed_shape_tokens:
            raise HonuaGpConfigurationError(
                f"{qualified} geometry token {name!r} is not supported; "
                f"supported tokens: {sorted(allowed_shape_tokens)}."
            )
    return tuple(cleaned)


def _bind_export_args(qualified: str, args: Sequence[Any], kwargs: Mapping[str, Any]) -> _ExportSpec:
    allow_geometry = qualified == _FC_QUALIFIED
    param_order = _FC_PARAMS if allow_geometry else _TABLE_PARAMS
    bound = bind_named_args(qualified, param_order, (args, kwargs))
    if "in_table" not in bound or "field_names" not in bound:
        raise HonuaGpConfigurationError(f"{qualified} requires in_table and field_names arguments.")
    allowed_tokens = _SUPPORTED_SHAPE_TOKENS if allow_geometry else frozenset()
    fields = _normalize_fields(bound["field_names"], qualified=qualified, allowed_shape_tokens=allowed_tokens)
    return _ExportSpec(
        qualified=qualified,
        in_table=str(bound["in_table"]),
        field_names=fields,
        where_clause=bound.get("where_clause"),
        spatial_reference=bound.get("spatial_reference"),
        skip_nulls=bool(bound.get("skip_nulls", False)),
        null_value=bound.get("null_value"),
        allow_geometry=allow_geometry,
    )


def _iter_coords(coords: Any) -> list[tuple[float, float]]:
    if not isinstance(coords, Sequence) or isinstance(coords, (str, bytes)):
        return []
    if len(coords) >= _XY_DIM and isinstance(coords[0], (int, float)) and isinstance(coords[1], (int, float)):
        return [(float(coords[0]), float(coords[1]))]
    out: list[tuple[float, float]] = []
    for item in coords:
        out.extend(_iter_coords(item))
    return out


def _geometry_xy(geometry: Any) -> tuple[float, float] | None:
    geojson = geometry_to_geojson(geometry)
    if geojson is None:
        return None
    if geojson.get("type") == "Point":
        coords = geojson.get("coordinates")
        if isinstance(coords, Sequence) and not isinstance(coords, (str, bytes)) and len(coords) >= _XY_DIM:
            return float(coords[0]), float(coords[1])
        return None
    pts = _iter_coords(geojson.get("coordinates"))
    if not pts:
        return None
    xs, ys = [pt[0] for pt in pts], [pt[1] for pt in pts]
    return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0


def _shape_token_value(geometry: Any, token: str) -> Any:
    if geometry is None:
        return None
    if token == "SHAPE@JSON":
        try:
            return json.dumps(geometry)
        except (TypeError, ValueError):
            return None
    if token == "SHAPE@":
        return geometry
    xy = _geometry_xy(geometry)
    if xy is None:
        return None
    if token == "SHAPE@X":
        return xy[0]
    return xy[1] if token == "SHAPE@Y" else xy


def _schema_field_types(source: Any) -> tuple[list[str], dict[str, str]]:
    schema_fn = getattr(source, "schema", None)
    if not callable(schema_fn):
        return [], {}
    try:
        schema = schema_fn()
    except (HonuaError, HonuaGpUnsupportedError, NotImplementedError):
        return [], {}
    names: list[str] = []
    types: dict[str, str] = {}
    for entry in getattr(schema, "fields", ()) or ():
        name = entry.get("name") if isinstance(entry, Mapping) else getattr(entry, "name", None)
        ftype = entry.get("type") if isinstance(entry, Mapping) else getattr(entry, "type", None)
        if isinstance(name, str) and name:
            if isinstance(ftype, str):
                types[name] = ftype
            if ftype != "esriFieldTypeGeometry":
                names.append(name)
    return names, types


def _resolve_wildcard_fields(
    requested: tuple[str, ...], schema_names: list[str], features: Sequence[Any]
) -> tuple[str, ...]:
    from .da import _attrs_for_feature

    if "*" not in requested:
        return requested
    inferred = schema_names or list(dict.fromkeys(k for feat in features for k in _attrs_for_feature(feat)))
    expanded = list(dict.fromkeys(col for name in requested for col in (inferred if name == "*" else (name,))))
    if not expanded:
        raise HonuaGpConfigurationError("Wildcard field_names='*' resolved to zero fields.")
    return tuple(expanded)


def _extract_feature_row(feature: Any, fields: tuple[str, ...], oid_field: str) -> list[Any]:
    from .da import _attrs_for_feature, _oid_from_feature

    attrs = _attrs_for_feature(feature)
    geometry = getattr(feature, "geometry", None)
    if geometry is None and isinstance(feature, Mapping):
        geometry = feature.get("geometry")
    row: list[Any] = []
    for field in fields:
        upper = field.upper()
        if upper in _SUPPORTED_SHAPE_TOKENS:
            row.append(_shape_token_value(geometry, upper))
        elif upper == "OID@":
            row.append(_oid_from_feature(feature, attrs, oid_field=oid_field))
        else:
            row.append(attrs.get(field))
    return row


def _null_replacement(field: str, null_value: Any) -> tuple[bool, Any]:
    if null_value is None:
        return False, None
    if isinstance(null_value, Mapping):
        return (True, null_value[field]) if field in null_value else (False, None)
    if field.upper() == "SHAPE@XY":
        if isinstance(null_value, Sequence) and not isinstance(null_value, (str, bytes)) and len(null_value) == _XY_DIM:
            return True, (float(null_value[0]), float(null_value[1]))
        if isinstance(null_value, (int, float)) and not isinstance(null_value, bool):
            return True, (float(null_value), float(null_value))
    return True, null_value


def _prepare_rows(
    features: Sequence[Any], spec: _ExportSpec, context: tuple[tuple[str, ...], str]
) -> list[list[Any]]:
    fields, oid_field = context
    rows: list[list[Any]] = []
    for feature in features:
        raw_row = _extract_feature_row(feature, fields, oid_field)
        if spec.skip_nulls and any(val is None for val in raw_row):
            continue
        cleaned: list[Any] = []
        for field, val in zip(fields, raw_row, strict=True):
            if val is None:
                has_rep, rep = _null_replacement(field, spec.null_value)
                cleaned.append(rep if has_rep else None)
            else:
                cleaned.append(val)
        rows.append(cleaned)
    return rows


def _empty_column_dtype(field: str, schema_type: str | None) -> Any:
    upper = field.upper()
    if upper == "SHAPE@XY":
        return ("f8", (_XY_DIM,))
    if upper in {"SHAPE@X", "SHAPE@Y"} or schema_type in _FLOAT_SCHEMA_TYPES:
        return "f8"
    if upper == "OID@" or schema_type in _INT_SCHEMA_TYPES:
        return "i8"
    if schema_type in _STR_SCHEMA_TYPES or upper == "SHAPE@JSON":
        return "U1"
    return "O"


def _infer_column_spec(field: str, col_values: list[Any], schema_type: str | None) -> tuple[Any, list[Any]]:
    upper = field.upper()
    if not col_values:
        return _empty_column_dtype(field, schema_type), col_values
    if upper == "SHAPE@XY":
        return ("f8", (_XY_DIM,)), [
            (math.nan, math.nan) if val is None else (float(val[0]), float(val[1])) for val in col_values
        ]
    if upper in {"SHAPE@X", "SHAPE@Y"}:
        return "f8", [math.nan if val is None else float(val) for val in col_values]
    if upper == "SHAPE@":
        return "O", col_values
    non_null = [val for val in col_values if val is not None]
    has_null = len(non_null) < len(col_values)
    if not non_null:
        return ("f8", [math.nan] * len(col_values)) if schema_type in _FLOAT_SCHEMA_TYPES else ("O", col_values)
    if not has_null and all(isinstance(val, bool) for val in non_null):
        return "?", col_values
    if not has_null and all(isinstance(val, int) and not isinstance(val, bool) for val in non_null):
        return "i8", col_values
    if all(isinstance(val, (int, float)) and not isinstance(val, bool) for val in non_null):
        if not has_null or any(isinstance(val, float) for val in non_null) or schema_type in _FLOAT_SCHEMA_TYPES:
            return "f8", [math.nan if val is None else float(val) for val in col_values]
        return "O", col_values
    if not has_null and all(isinstance(val, str) for val in non_null):
        return f"U{max(1, max(len(val) for val in non_null))}", col_values
    return "O", col_values


def _build_structured_array(
    np: Any, fields: tuple[str, ...], rows_and_types: tuple[list[list[Any]], Mapping[str, str]]
) -> Any:
    rows, schema_types = rows_and_types
    dtypes: list[tuple[str, Any]] = []
    columns: list[list[Any]] = []
    for col_idx, field in enumerate(fields):
        col_dtype, coerced_col = _infer_column_spec(field, [row[col_idx] for row in rows], schema_types.get(field))
        dtypes.append((field, col_dtype))
        columns.append(coerced_col)
    struct_dtype = np.dtype(dtypes)
    if not rows:
        return np.empty(0, dtype=struct_dtype)
    tuples = [tuple(columns[col_idx][row_idx] for col_idx in range(len(fields))) for row_idx in range(len(rows))]
    return np.array(tuples, dtype=struct_dtype)


def _fetch_features(spec: _ExportSpec) -> tuple[list[Any], tuple[str, ...], str, dict[str, str]]:
    from .da import _client_source, _combine_where, _resolve_oid_field

    source, alias = _client_source(spec.in_table)
    oid_field = _resolve_oid_field(source)
    schema_names, schema_types = _schema_field_types(source)
    query_kwargs: dict[str, Any] = {}
    combined = _combine_where(getattr(alias, "where", None) if alias is not None else None, spec.where_clause)
    if combined:
        query_kwargs["where"] = combined
    if "*" not in spec.field_names:
        out_fields = [
            oid_field if name.upper() == "OID@" else name
            for name in spec.field_names
            if name.upper() not in _SUPPORTED_SHAPE_TOKENS
        ]
        if out_fields:
            query_kwargs["out_fields"] = tuple(dict.fromkeys(out_fields))
    query_kwargs["return_geometry"] = any(name.upper() in _SUPPORTED_SHAPE_TOKENS for name in spec.field_names)
    if spec.spatial_reference is not None:
        query_kwargs["out_sr"] = spec.spatial_reference
    features = list(source.iter_features(**query_kwargs))
    resolved_fields = _resolve_wildcard_fields(spec.field_names, schema_names, features)
    return features, resolved_fields, oid_field, schema_types


def _export_to_numpy(qualified: str, args: Sequence[Any], kwargs: Mapping[str, Any]) -> Any:
    if qualified == _FC_QUALIFIED:
        explode = kwargs.get("explode_to_points")
        if explode is None and len(args) > _EXPLODE_ARG_INDEX:
            explode = args[_EXPLODE_ARG_INDEX]
        if explode:
            raise_unsupported(
                f"{_FC_QUALIFIED}(explode_to_points=True)",
                args=args,
                kwargs=kwargs,
                compat_anchor=anchor_for(_FC_QUALIFIED),
                replacement_hint="explode_to_points is not supported by honua-gp; omit it or pass False.",
            )
    session = get_session()
    with record_call(qualified, args=args, kwargs=kwargs, writer=session.audit_writer()) as record:
        spec = _bind_export_args(qualified, args, kwargs)
        np = _require_numpy(qualified)
        try:
            features, fields, oid_field, schema_types = _fetch_features(spec)
            rows = _prepare_rows(features, spec, (fields, oid_field))
            array = _build_structured_array(np, fields, (rows, schema_types))
        except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError):
            raise
        except _BACKEND_ERRORS as exc:
            raise ExecuteError(
                f"{qualified} failed: {exc}",
                function=qualified,
                error_kind=exc.__class__.__name__,
                compat_anchor=anchor_for(qualified),
                cause=exc,
            ) from exc
        record["result_shape"] = _shape_of({"rows": int(len(array)), "fields": len(fields)})
        return array


def feature_class_to_numpy_array(*args: Any, **kwargs: Any) -> Any:
    """Materialize a feature class into a structured ``numpy.ndarray``."""

    return _export_to_numpy(_FC_QUALIFIED, args, kwargs)


def table_to_numpy_array(*args: Any, **kwargs: Any) -> Any:
    """Materialize a table into a structured ``numpy.ndarray``."""

    return _export_to_numpy(_TABLE_QUALIFIED, args, kwargs)


__all__ = ["feature_class_to_numpy_array", "table_to_numpy_array"]
