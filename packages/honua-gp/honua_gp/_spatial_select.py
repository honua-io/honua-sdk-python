"""Spatial layer selection (``management.SelectLayerByLocation``).

Evaluates spatial relationships against a layer's ``Source`` via Honua's
FeatureServer spatial-filter query contract, then changes the layer's selection
by the matched object ids so ``GetCount``, cursors and GP tools honour it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from honua_sdk.errors import HonuaError

from ._audit import _shape_of, record_call
from ._compat import anchor_for, entry_for
from ._dispatch import raise_unsupported
from ._distance import Distance, parse_optional_distance
from ._errors import ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError
from ._geojson import geometry_to_geojson, materialize_feature_collection
from ._layer_reads import LayerReader, dataset_srid, layer_alias
from ._projector_helpers import bind_named_args
from ._selection import SELECTION_TYPES, Selection, change_selection
from ._session import HonuaSession, get_session

_QUALIFIED = "management.SelectLayerByLocation"
_PARAM_ORDER: tuple[str, ...] = (
    "in_layer",
    "overlap_type",
    "select_features",
    "search_distance",
    "selection_type",
    "invert_spatial_relationship",
)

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
    distance: Distance | None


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


def _validate_spatial_options(spec: _SpatialSelectSpec, *, session: HonuaSession) -> _SpatialQuerySpec:
    if spec.selection_type not in SELECTION_TYPES:
        raise HonuaGpConfigurationError(
            f"SelectLayerByLocation selection_type={spec.selection_type!r} is not recognized; "
            f"expected one of {sorted(SELECTION_TYPES)}."
        )
    relationship = _OVERLAP_TO_REL.get(spec.overlap_type)
    if relationship is None:
        raise HonuaGpConfigurationError(
            f"SelectLayerByLocation overlap_type={spec.overlap_type!r} is not supported; "
            f"supported values: {sorted(_OVERLAP_TO_REL)}."
        )
    distance = parse_optional_distance(
        f"{_QUALIFIED} search_distance", spec.search_distance, lambda: dataset_srid(spec.in_layer, session=session)
    )
    if spec.overlap_type == "WITHIN_A_DISTANCE" and (distance is None or distance.magnitude <= 0):
        raise HonuaGpConfigurationError(
            "SelectLayerByLocation overlap_type='WITHIN_A_DISTANCE' requires a positive search_distance."
        )
    if distance is not None and spec.overlap_type not in _DISTANCE_OVERLAP_TYPES:
        raise HonuaGpConfigurationError(
            f"SelectLayerByLocation search_distance is only supported for INTERSECT and WITHIN_A_DISTANCE, "
            f"not {spec.overlap_type!r}."
        )
    return _SpatialQuerySpec(relationship=relationship, distance=distance)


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


def _spatial_matches(
    layer: LayerReader, select_geoms: _SelectGeometries, query_spec: _SpatialQuerySpec
) -> frozenset[int]:
    matched: set[int] = set()
    for geom in select_geoms.geometries:
        spatial_filter: dict[str, Any] = {"geometry": geom, "relationship": query_spec.relationship}
        if select_geoms.srid is not None:
            spatial_filter["in_sr"] = select_geoms.srid
        if query_spec.distance is not None:
            spatial_filter["distance"], spatial_filter["units"] = query_spec.distance.for_server()
        matched |= layer.matching_ids(spatial_filter=spatial_filter)
    return frozenset(matched)


def _match_finder(spec: _SpatialSelectSpec, *, session: HonuaSession) -> Callable[[LayerReader], frozenset[int]]:
    if spec.selection_type == "CLEAR_SELECTION":
        return lambda _layer: frozenset()
    query_spec = _validate_spatial_options(spec, session=session)

    def find_matches(layer: LayerReader) -> frozenset[int]:
        matched = _spatial_matches(layer, _extract_select_geometries(spec.select_features, session), query_spec)
        return layer.matching_ids() - matched if spec.invert else matched

    return find_matches


def _asks_to_switch(args: Sequence[Any], kwargs: Mapping[str, Any]) -> bool:
    try:
        return _bind_args(args, kwargs).selection_type == "SWITCH_SELECTION"
    except HonuaGpConfigurationError:
        # The audited call binds again and reports the bad argument.
        return False


def select_layer_by_location(*args: Any, **kwargs: Any) -> Selection:
    """Execute ``management.SelectLayerByLocation`` and return a :class:`Selection`."""

    if entry_for(_QUALIFIED) is None:
        raise HonuaGpConfigurationError(f"{_QUALIFIED} is not registered in the compatibility manifest.")
    session = get_session()
    if _asks_to_switch(args, kwargs):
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
        alias = layer_alias(spec.in_layer, session=session)
        if alias is None:
            raise HonuaGpConfigurationError(
                f"SelectLayerByLocation requires a layer registered via MakeFeatureLayer; got {spec.in_layer!r}."
            )
        try:
            selection = change_selection(alias, spec.selection_type, _match_finder(spec, session=session))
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
        record["result_shape"] = _shape_of({"layer": alias.name, "count": selection.count})
        return selection


__all__ = ["select_layer_by_location"]
