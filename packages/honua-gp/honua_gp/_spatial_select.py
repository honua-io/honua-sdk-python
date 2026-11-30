"""Spatial layer selection (``management.SelectLayerByLocation``).

Evaluates spatial relationships against a layer's ``Source`` via Honua's
FeatureServer spatial-filter query contract, then commits the matched object
IDs as a SQL ``where`` predicate onto the in-process ``LayerAlias`` so
downstream ``GetCount``, cursors, and GP tools honour the selection.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from .management import Selection

from honua_sdk.errors import HonuaError

from ._audit import _shape_of, record_call
from ._compat import anchor_for, entry_for
from ._dispatch import raise_unsupported
from ._errors import ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError
from ._geojson import geometry_to_geojson, materialize_feature_collection
from ._output_artifact import output_source_for
from ._projector_helpers import bind_named_args
from ._resolve import descriptor_mapping, resolve
from ._session import HonuaSession, LayerAlias, get_session

_QUALIFIED = "management.SelectLayerByLocation"
_PARAM_ORDER: tuple[str, ...] = (
    "in_layer",
    "overlap_type",
    "select_features",
    "search_distance",
    "selection_type",
    "invert_spatial_relationship",
)
_SELECTION_TYPE_ARG_INDEX = 4

# Target-subject ArcPy CONTAINS/WITHIN map to filter-subject GeoServices duals.
_OVERLAP_TO_REL: dict[str, str] = {
    "INTERSECT": "intersects",
    "WITHIN_A_DISTANCE": "within-distance",
    "CONTAINS": "within",
    "COMPLETELY_CONTAINS": "within",
    "WITHIN": "contains",
    "COMPLETELY_WITHIN": "contains",
    "BOUNDARY_TOUCHES": "touches",
    "TOUCHES": "touches",
    "CROSSED_BY_THE_OUTLINE_OF": "crosses",
    "CROSSES": "crosses",
    "OVERLAPS": "overlaps",
    "ARE_IDENTICAL_TO": "esriSpatialRelEquals",
    "EQUALS": "esriSpatialRelEquals",
    "ENVELOPE_INTERSECTS": "envelope-intersects",
}
_DISTANCE_OVERLAP_TYPES = frozenset({"INTERSECT", "WITHIN_A_DISTANCE"})
_SELECTION_TYPES = frozenset({
    "NEW_SELECTION", "ADD_TO_SELECTION", "REMOVE_FROM_SELECTION",
    "SUBSET_SELECTION", "CLEAR_SELECTION", "SWITCH_SELECTION",
})
_DISTANCE_UNITS: dict[str, tuple[float, str]] = {
    "meters": (1.0, "meters"), "meter": (1.0, "meters"), "m": (1.0, "meters"),
    "kilometers": (1.0, "kilometers"), "kilometer": (1.0, "kilometers"), "km": (1.0, "kilometers"),
    "feet": (1.0, "feet"), "foot": (1.0, "feet"), "ft": (1.0, "feet"),
    "miles": (1.0, "miles"), "mile": (1.0, "miles"), "mi": (1.0, "miles"), "miles_int": (1.0, "miles"),
    "yards": (0.9144, "meters"), "yard": (0.9144, "meters"), "yd": (0.9144, "meters"),
    "nauticalmiles": (1852.0, "meters"), "nauticalmile": (1852.0, "meters"),
    "nautical_miles": (1852.0, "meters"), "nautical_mile": (1852.0, "meters"), "nmi": (1852.0, "meters"),
}
_BACKEND_ERRORS = (HonuaError, RuntimeError, ValueError, TypeError, KeyError, OSError)


@dataclass(frozen=True)
class _SpatialSelectSpec:
    in_layer: Any
    overlap_type: str
    select_features: Any
    search_distance: Any
    selection_type: str
    invert: bool


@dataclass(frozen=True)
class _SelectGeometries:
    geometries: tuple[dict[str, Any], ...]
    srid: int | None


@dataclass(frozen=True)
class _SpatialQuerySpec:
    relationship: str
    distance_spec: tuple[float, str] | None
    oid_field: str


def _parse_invert_flag(value: Any) -> bool:
    if value in (None, False):
        return False
    if value is True:
        return True
    if isinstance(value, str):
        token = value.strip().upper()
        if token in {"", "NOT_INVERT", "FALSE"}:
            return False
        if token in {"INVERT", "TRUE"}:
            return True
    raise HonuaGpConfigurationError(
        f"SelectLayerByLocation invert_spatial_relationship={value!r} is not recognized; "
        "expected 'NOT_INVERT', 'INVERT', False, or True."
    )


def _bind_args(args: Sequence[Any], kwargs: Mapping[str, Any]) -> _SpatialSelectSpec:
    bound = bind_named_args(_QUALIFIED, _PARAM_ORDER, (args, kwargs))
    if "in_layer" not in bound:
        raise HonuaGpConfigurationError("SelectLayerByLocation requires an in_layer argument.")
    raw_overlap = bound.get("overlap_type")
    overlap_type = "INTERSECT" if raw_overlap in (None, "") else str(raw_overlap).strip().upper()
    raw_sel = bound.get("selection_type")
    selection_type = "NEW_SELECTION" if raw_sel in (None, "") else str(raw_sel).strip().upper()
    return _SpatialSelectSpec(
        in_layer=bound["in_layer"],
        overlap_type=overlap_type,
        select_features=bound.get("select_features"),
        search_distance=bound.get("search_distance"),
        selection_type=selection_type,
        invert=_parse_invert_flag(bound.get("invert_spatial_relationship")),
    )


def _parse_distance(value: Any) -> tuple[float, str] | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise HonuaGpConfigurationError(f"SelectLayerByLocation search_distance {value!r} is not a number.")
    if isinstance(value, (int, float)):
        magnitude = float(value)
        if not math.isfinite(magnitude) or magnitude < 0:
            raise HonuaGpConfigurationError(f"SelectLayerByLocation search_distance {value!r} must be >= 0.")
        return magnitude, "meters"
    if not isinstance(value, str):
        raise HonuaGpConfigurationError(
            f"SelectLayerByLocation search_distance {value!r} must be a number or linear-unit string."
        )
    parts = value.strip().split()
    try:
        magnitude = float(parts[0])
    except ValueError as exc:
        raise HonuaGpConfigurationError(f"SelectLayerByLocation search_distance {value!r} is not numeric.") from exc
    if not math.isfinite(magnitude) or magnitude < 0:
        raise HonuaGpConfigurationError(f"SelectLayerByLocation search_distance {value!r} must be >= 0.")
    unit_token = "_".join(parts[1:]).lower() if len(parts) > 1 else "meters"
    converted = _DISTANCE_UNITS.get(unit_token)
    if converted is None:
        raise HonuaGpConfigurationError(
            f"SelectLayerByLocation search_distance unit {unit_token!r} is not supported; "
            "supported units: Meters, Kilometers, Feet, Miles, Yards, NauticalMiles."
        )
    return magnitude * converted[0], converted[1]


def _validate_spatial_options(spec: _SpatialSelectSpec) -> tuple[str, tuple[float, str] | None]:
    if spec.selection_type not in _SELECTION_TYPES:
        raise HonuaGpConfigurationError(
            f"SelectLayerByLocation selection_type={spec.selection_type!r} is not recognized; "
            f"expected one of {sorted(_SELECTION_TYPES)}."
        )
    relationship = _OVERLAP_TO_REL.get(spec.overlap_type)
    if relationship is None:
        raise HonuaGpConfigurationError(
            f"SelectLayerByLocation overlap_type={spec.overlap_type!r} is not supported; "
            f"supported values: {sorted(_OVERLAP_TO_REL)}."
        )
    distance_spec = _parse_distance(spec.search_distance)
    if spec.overlap_type == "WITHIN_A_DISTANCE" and (distance_spec is None or distance_spec[0] <= 0):
        raise HonuaGpConfigurationError(
            "SelectLayerByLocation overlap_type='WITHIN_A_DISTANCE' requires a positive search_distance."
        )
    if distance_spec is not None and spec.overlap_type not in _DISTANCE_OVERLAP_TYPES:
        raise HonuaGpConfigurationError(
            f"SelectLayerByLocation search_distance is only supported for INTERSECT and WITHIN_A_DISTANCE, "
            f"not {spec.overlap_type!r}."
        )
    return relationship, distance_spec


def _srid_from_mapping(mapping: Mapping[str, Any]) -> int | None:
    sr = mapping.get("spatialReference")
    if not isinstance(sr, Mapping):
        return None
    candidate = sr.get("latestWkid") or sr.get("wkid")
    return candidate if isinstance(candidate, int) and not isinstance(candidate, bool) and candidate > 0 else None


def _geometries_from_mapping(raw: Mapping[str, Any]) -> _SelectGeometries:
    srid = _srid_from_mapping(raw)
    if raw.get("type") == "FeatureCollection":
        geoms = [
            geom for item in (raw.get("features") or ())
            if isinstance(item, Mapping) and (geom := geometry_to_geojson(item.get("geometry"))) is not None
        ]
        return _SelectGeometries(geometries=tuple(geoms), srid=srid)
    if raw.get("type") == "Feature":
        geom = geometry_to_geojson(raw.get("geometry"))
        return _SelectGeometries(geometries=(geom,) if geom is not None else (), srid=srid)
    geom = geometry_to_geojson(raw)
    if geom is None and {"xmin", "ymin", "xmax", "ymax"} <= set(raw):
        geom = dict(raw)
    if geom is None:
        raise HonuaGpConfigurationError(
            "SelectLayerByLocation select_features mapping must be a GeoJSON FeatureCollection, "
            "Feature, geometry, or GeoServices geometry/envelope."
        )
    return _SelectGeometries(geometries=(geom,), srid=srid)


def _extract_select_geometries(select_features: Any, session: HonuaSession) -> _SelectGeometries:
    if select_features is None or (isinstance(select_features, str) and not select_features.strip()):
        raise HonuaGpConfigurationError(
            "SelectLayerByLocation requires select_features unless selection_type='CLEAR_SELECTION'."
        )
    if isinstance(select_features, Mapping):
        return _geometries_from_mapping(select_features)
    materialized = materialize_feature_collection(select_features, session=session)
    geoms = [
        dict(geom) for feature in materialized.collection.get("features", ())
        if isinstance(feature, Mapping) and isinstance(geom := feature.get("geometry"), Mapping)
    ]
    return _SelectGeometries(geometries=tuple(geoms), srid=materialized.srid)


def _format_oid_literal(oid: Any) -> str:
    if isinstance(oid, bool):
        return "1" if oid else "0"
    if isinstance(oid, int):
        return str(oid)
    return "'" + str(oid).replace("'", "''") + "'"


def _oid_in_clause(oid_field: str, matched_oids: set[Any]) -> str:
    if not matched_oids:
        return "1 = 0"
    ordered = sorted(matched_oids, key=lambda val: (isinstance(val, str), val))
    return f"{oid_field} IN ({', '.join(_format_oid_literal(oid) for oid in ordered)})"


def _inverted_oid_clause(oid_field: str, matched_oids: set[Any]) -> str:
    if not matched_oids:
        return "1 = 1"
    return f"NOT ({_oid_in_clause(oid_field, matched_oids)})"


def _collect_matched_oids(
    source: Any, select_geoms: _SelectGeometries, query_spec: _SpatialQuerySpec
) -> set[Any]:
    from .da import _attrs_for_feature, _oid_from_feature

    matched: set[Any] = set()
    for geom in select_geoms.geometries:
        spatial_filter: dict[str, Any] = {"geometry": geom, "relationship": query_spec.relationship}
        if select_geoms.srid is not None:
            spatial_filter["in_sr"] = select_geoms.srid
        if query_spec.distance_spec is not None:
            spatial_filter["distance"] = query_spec.distance_spec[0]
            spatial_filter["units"] = query_spec.distance_spec[1]
        for feature in source.iter_features(
            out_fields=(query_spec.oid_field,),
            return_geometry=False,
            spatial_filter=spatial_filter,
        ):
            oid = _oid_from_feature(feature, _attrs_for_feature(feature), oid_field=query_spec.oid_field)
            if oid is not None:
                matched.add(oid)
    return matched


def _target_source(session: HonuaSession, alias: LayerAlias) -> Any:
    output_src = output_source_for(alias)
    if output_src is not None:
        raise output_src.refusal(
            _QUALIFIED,
            "honua_gp does not evaluate spatial selections against inline GP job results",
        )
    client = session.client()
    if not hasattr(client, "source"):
        raise HonuaGpConfigurationError("Configured Honua client does not expose Source facade.")
    resolved = resolve(alias.name, session=session)
    return client.source(descriptor_mapping(resolved, session=session))


def _compute_candidate_where(
    session: HonuaSession, alias: LayerAlias, spec: _SpatialSelectSpec
) -> str | None:
    from .da import _resolve_oid_field
    from .management import _apply_selection

    if spec.selection_type == "CLEAR_SELECTION":
        return None
    relationship, distance_spec = _validate_spatial_options(spec)
    source = _target_source(session, alias)
    select_geoms = _extract_select_geometries(spec.select_features, session)
    oid_field = _resolve_oid_field(source)
    query_spec = _SpatialQuerySpec(relationship=relationship, distance_spec=distance_spec, oid_field=oid_field)
    matched = _collect_matched_oids(source, select_geoms, query_spec)
    spatial_where = (
        _inverted_oid_clause(oid_field, matched) if spec.invert else _oid_in_clause(oid_field, matched)
    )
    return _apply_selection(alias.where, spec.selection_type, spatial_where)


def select_layer_by_location(*args: Any, **kwargs: Any) -> Selection:
    """Execute ``management.SelectLayerByLocation`` and return a :class:`Selection`."""

    from .management import Selection, _layer_count

    if entry_for(_QUALIFIED) is None:
        raise HonuaGpConfigurationError(f"{_QUALIFIED} is not registered in the compatibility manifest.")
    session = get_session()
    raw_sel = kwargs.get("selection_type")
    if raw_sel is None and len(args) > _SELECTION_TYPE_ARG_INDEX:
        raw_sel = args[_SELECTION_TYPE_ARG_INDEX]
    if isinstance(raw_sel, str) and raw_sel.strip().upper() == "SWITCH_SELECTION":
        raise_unsupported(
            f"{_QUALIFIED}(selection_type=SWITCH_SELECTION)",
            args=args,
            kwargs=kwargs,
            compat_anchor=anchor_for(_QUALIFIED),
            replacement_hint=(
                "SWITCH_SELECTION depends on inverting the prior selection set. "
                "Re-issue SelectLayerByLocation with invert_spatial_relationship='INVERT' instead."
            ),
        )
    with record_call(_QUALIFIED, args=args, kwargs=kwargs, writer=session.audit_writer()) as record:
        spec = _bind_args(args, kwargs)
        alias = session.get_layer(spec.in_layer) if isinstance(spec.in_layer, str) else None
        if alias is None:
            raise HonuaGpConfigurationError(
                f"SelectLayerByLocation requires a layer registered via MakeFeatureLayer; got {spec.in_layer!r}."
            )
        try:
            candidate_where = _compute_candidate_where(session, alias, spec)
            count = _layer_count(session, alias, candidate_where)
        except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError):
            raise
        except _BACKEND_ERRORS as exc:
            raise ExecuteError(
                f"{_QUALIFIED} failed: {exc}",
                function=_QUALIFIED,
                error_kind=exc.__class__.__name__,
                compat_anchor=anchor_for(_QUALIFIED),
                cause=exc,
            ) from exc
        alias.where = candidate_where
        alias.selection = {
            "selection_type": spec.selection_type,
            "where": candidate_where,
            "overlap_type": spec.overlap_type,
            "invert": spec.invert,
        }
        record["result_shape"] = _shape_of({"layer": alias.name, "count": count})
        return Selection(
            layer_name=alias.name,
            count=count,
            where=candidate_where,
            selection_type=spec.selection_type,
        )


__all__ = ["select_layer_by_location"]
