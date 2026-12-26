"""Projection adapters for server-backed analysis overlay and proximity tools.

Covers:
* ``analysis.Clip`` -> ``overlay.clip``
* ``analysis.Intersect`` -> ``overlay.intersect``
* ``analysis.Union`` -> ``overlay.union``
* ``analysis.Erase`` -> ``overlay.erase``
* ``analysis.Near`` -> ``proximity.near``
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ._distance import METRES, Distance, linear_unit, measures_degrees, parse_optional_distance
from ._errors import HonuaGpConfigurationError
from ._geojson import ensure_compatible_crs, materialize_feature_collection
from ._layer_reads import dataset_srid
from ._projector_helpers import FlagRule, TokenRule, reject_flag, reject_if_set, reject_token, reserve_output
from ._session import HonuaSession


@dataclass(frozen=True)
class _NamedInput:
    key: str
    ref: Any


@dataclass(frozen=True)
class _TwoCollectionSpec:
    tool: str
    first: _NamedInput
    second: _NamedInput

_BINARY_OVERLAY_INPUTS = 2


def extract_two_layers(value: Any, *, tool: str) -> tuple[Any, Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != _BINARY_OVERLAY_INPUTS:
        raise HonuaGpConfigurationError(
            f"{tool} requires a 2-element sequence of input layers; got {value!r}."
        )
    first, second = value[0], value[1]
    if isinstance(first, (list, tuple)) or isinstance(second, (list, tuple)):
        raise HonuaGpConfigurationError(
            f"{tool} ranked [layer, rank] input pairs are not supported by the shim; pass plain layer names."
        )
    return first, second


def extract_single_source(value: Any, *, tool: str) -> Any:
    if isinstance(value, str):
        return value
    if isinstance(value, Sequence) and not isinstance(value, bytes):
        if len(value) != 1:
            raise HonuaGpConfigurationError(
                f"{tool} currently supports exactly one source input layer; got {len(value)}."
            )
        return value[0]
    return value


def _bind_two_collections(
    spec: _TwoCollectionSpec,
    *,
    session: HonuaSession,
    projected: Any,
) -> None:
    first_layer = materialize_feature_collection(spec.first.ref, session=session)
    second_layer = materialize_feature_collection(spec.second.ref, session=session)
    common_srid = ensure_compatible_crs(first_layer, second_layer, tool=spec.tool)
    projected.inputs = {spec.first.key: first_layer.collection, spec.second.key: second_layer.collection}
    projected.audit_inputs = {
        spec.first.key: first_layer.audit_tag,
        spec.second.key: second_layer.audit_tag,
    }
    projected.origin = first_layer.origin
    projected.srid = common_srid


def project_clip(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_if_set(
        "analysis.Clip cluster_tolerance", bound.get("cluster_tolerance"),
        reason="cluster tolerance is not modelled by overlay.clip.",
    )
    reserve_output(bound.get("out_feature_class"), session=session, projected=projected)
    _bind_two_collections(
        _TwoCollectionSpec(
            "analysis.Clip",
            _NamedInput("input", bound.get("in_features")),
            _NamedInput("clip", bound.get("clip_features")),
        ),
        session=session,
        projected=projected,
    )


def project_intersect(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_token(
        "analysis.Intersect join_attributes", bound.get("join_attributes"),
        rule=TokenRule(("ALL",), "overlay.intersect always merges all input and overlay attributes."),
    )
    reject_if_set(
        "analysis.Intersect cluster_tolerance", bound.get("cluster_tolerance"),
        reason="cluster tolerance is not modelled by overlay.intersect.",
    )
    reject_token(
        "analysis.Intersect output_type", bound.get("output_type"),
        rule=TokenRule(("INPUT",), "overlay.intersect preserves the intersection geometry type."),
    )
    first, second = extract_two_layers(bound.get("in_features"), tool="analysis.Intersect")
    reserve_output(bound.get("out_feature_class"), session=session, projected=projected)
    _bind_two_collections(
        _TwoCollectionSpec("analysis.Intersect", _NamedInput("input", first), _NamedInput("overlay", second)),
        session=session,
        projected=projected,
    )


def project_union(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_token(
        "analysis.Union join_attributes", bound.get("join_attributes"),
        rule=TokenRule(("ALL",), "overlay.union always carries input and merged overlay attributes."),
    )
    reject_if_set(
        "analysis.Union cluster_tolerance", bound.get("cluster_tolerance"),
        reason="cluster tolerance is not modelled by overlay.union.",
    )
    reject_flag(
        "analysis.Union gaps",
        bound.get("gaps"),
        rule=FlagRule("true", "GAPS", "NO_GAPS", "overlay.union always preserves gap handling."),
    )
    first, second = extract_two_layers(bound.get("in_features"), tool="analysis.Union")
    reserve_output(bound.get("out_feature_class"), session=session, projected=projected)
    _bind_two_collections(
        _TwoCollectionSpec("analysis.Union", _NamedInput("input", first), _NamedInput("overlay", second)),
        session=session,
        projected=projected,
    )


def project_erase(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_if_set(
        "analysis.Erase cluster_tolerance", bound.get("cluster_tolerance"),
        reason="cluster tolerance is not modelled by overlay.erase.",
    )
    reserve_output(bound.get("out_feature_class"), session=session, projected=projected)
    _bind_two_collections(
        _TwoCollectionSpec(
            "analysis.Erase",
            _NamedInput("input", bound.get("in_features")),
            _NamedInput("erase", bound.get("erase_features")),
        ),
        session=session,
        projected=projected,
    )


def _near_radius_for_server(radius: Distance, srid: int | None) -> float:
    """proximity.near reads the radius in metres on degree layers and in the layer's own unit otherwise."""

    unit = METRES if measures_degrees(srid) else linear_unit(srid)
    if unit is None:
        raise HonuaGpConfigurationError(
            "analysis.Near search_radius needs a layer whose unit honua_gp knows; "
            f"the inputs' spatial reference is {srid!r}."
        )
    return radius.in_unit(unit)


def project_near(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_flag(
        "analysis.Near location",
        bound.get("location"),
        rule=FlagRule("false", "LOCATION", "NO_LOCATION", "proximity.near emits NEAR_FID and NEAR_DIST only."),
    )
    reject_flag(
        "analysis.Near angle",
        bound.get("angle"),
        rule=FlagRule("false", "ANGLE", "NO_ANGLE", "proximity.near emits NEAR_FID and NEAR_DIST only."),
    )
    reject_token(
        "analysis.Near method", bound.get("method"),
        rule=TokenRule(("PLANAR",), "proximity.near computes planar CRS-unit distances; GEODESIC is not modelled."),
    )
    reject_if_set(
        "analysis.Near field_names", bound.get("field_names"),
        reason="proximity.near always writes NEAR_FID and NEAR_DIST.",
    )
    reject_if_set(
        "analysis.Near distance_unit", bound.get("distance_unit"),
        reason="proximity.near computes planar CRS-unit distances without unit conversion.",
    )
    in_target = bound.get("in_features")
    radius = parse_optional_distance(
        "analysis.Near search_radius", bound.get("search_radius"), lambda: dataset_srid(in_target, session=session)
    )
    near_source = extract_single_source(bound.get("near_features"), tool="analysis.Near")
    _bind_two_collections(
        _TwoCollectionSpec("analysis.Near", _NamedInput("input", in_target), _NamedInput("near", near_source)),
        session=session,
        projected=projected,
    )
    if radius is not None and radius.magnitude > 0:
        server_radius = _near_radius_for_server(radius, projected.srid)
        projected.inputs["searchRadius"] = server_radius
        projected.audit_inputs["searchRadius"] = server_radius
    projected.output_name = in_target if isinstance(in_target, str) and in_target else None
    projected.in_place_output = True


ANALYSIS_OVERLAY_PROJECTORS = {
    "analysis.Clip": project_clip,
    "analysis.Intersect": project_intersect,
    "analysis.Union": project_union,
    "analysis.Erase": project_erase,
    "analysis.Near": project_near,
}

__all__ = [
    "ANALYSIS_OVERLAY_PROJECTORS",
    "extract_single_source",
    "extract_two_layers",
]
