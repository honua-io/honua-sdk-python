"""Projection adapters for server-backed analysis overlay and proximity tools.

Covers:
* ``analysis.Clip`` -> ``overlay.clip``
* ``analysis.Intersect`` -> ``overlay.intersect``
* ``analysis.Union`` -> ``overlay.union``
* ``analysis.Erase`` -> ``overlay.erase``
* ``analysis.Near`` -> ``proximity.near``
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from ._errors import HonuaGpConfigurationError
from ._geojson import materialize_feature_collection
from ._session import HonuaSession


def audit_collection_tag(where: str | None) -> str:
    if where:
        return f"<GeoJSON FeatureCollection where={where!r}>"
    return "<GeoJSON FeatureCollection>"


def extract_two_layers(value: Any, *, tool: str) -> tuple[Any, Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 2:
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


def reject_if_set(label: str, value: Any, *, reason: str) -> None:
    if value is None:
        return
    if isinstance(value, str) and not value.strip():
        return
    if isinstance(value, (list, tuple, dict)) and len(value) == 0:
        return
    raise HonuaGpConfigurationError(f"{label}={value!r} is not supported by the shim; {reason}")


def reject_token(label: str, value: Any, *, spec: tuple[tuple[str, ...], str]) -> None:
    allowed, reason = spec
    if value is None:
        return
    if isinstance(value, str) and value.strip().upper() in allowed:
        return
    raise HonuaGpConfigurationError(f"{label}={value!r} is not supported by the shim; {reason}")


def reject_flag(label: str, value: Any, *, expected: tuple[str, str, str]) -> None:
    default_kind, true_token, false_token = expected
    if value is None:
        return
    default_bool = default_kind == "true"
    if isinstance(value, bool):
        is_default = value is default_bool
    elif isinstance(value, str):
        token = value.strip().upper()
        is_default = (token == true_token and default_bool) or (token == false_token and not default_bool)
    else:
        is_default = False
    if not is_default:
        raise HonuaGpConfigurationError(f"{label}={value!r} is not supported by the shim.")


def reserve_output(name: Any, *, session: HonuaSession, projected: Any) -> None:
    if not isinstance(name, str) or not name:
        return
    if not session.overwrite_output and session.get_layer(name) is not None:
        raise HonuaGpConfigurationError(
            f"Layer alias {name!r} already exists; set env.overwriteOutput = True to replace."
        )
    projected.output_name = name


def _bind_two_collections(
    pair: tuple[tuple[str, Any], tuple[str, Any]],
    *,
    session: HonuaSession,
    projected: Any,
) -> None:
    (first_key, first_ref), (second_key, second_ref) = pair
    first_layer = materialize_feature_collection(first_ref, session=session)
    second_layer = materialize_feature_collection(second_ref, session=session)
    projected.inputs = {first_key: first_layer.collection, second_key: second_layer.collection}
    projected.audit_inputs = {
        first_key: audit_collection_tag(first_layer.where),
        second_key: audit_collection_tag(second_layer.where),
    }
    projected.origin = first_layer.origin


def _parse_near_radius(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise HonuaGpConfigurationError(f"analysis.Near search_radius {value!r} is not a number.")
    if isinstance(value, (int, float)):
        magnitude = float(value)
        if not math.isfinite(magnitude) or magnitude < 0:
            raise HonuaGpConfigurationError(
                f"analysis.Near search_radius {value!r} must be a non-negative finite number."
            )
        return magnitude if magnitude > 0 else None
    if not isinstance(value, str):
        raise HonuaGpConfigurationError(
            f"analysis.Near search_radius {value!r} must be a non-negative number in CRS units."
        )
    stripped = value.strip()
    if not stripped:
        return None
    parts = stripped.split()
    if len(parts) > 1:
        raise HonuaGpConfigurationError(
            f"analysis.Near search_radius={value!r} carries a linear unit, but honua-server's "
            "proximity.near evaluates planar CRS units without unit conversion. Pass a numeric "
            "value in the input layer's CRS units."
        )
    try:
        magnitude = float(parts[0])
    except ValueError as exc:
        raise HonuaGpConfigurationError(
            f"analysis.Near search_radius {value!r} is not a valid number."
        ) from exc
    if not math.isfinite(magnitude) or magnitude < 0:
        raise HonuaGpConfigurationError(
            f"analysis.Near search_radius {value!r} must be a non-negative finite number."
        )
    return magnitude if magnitude > 0 else None


def project_clip(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_if_set(
        "analysis.Clip cluster_tolerance", bound.get("cluster_tolerance"),
        reason="cluster tolerance is not modelled by overlay.clip.",
    )
    reserve_output(bound.get("out_feature_class"), session=session, projected=projected)
    _bind_two_collections(
        (("input", bound.get("in_features")), ("clip", bound.get("clip_features"))),
        session=session,
        projected=projected,
    )


def project_intersect(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_token(
        "analysis.Intersect join_attributes", bound.get("join_attributes"),
        spec=(("ALL",), "overlay.intersect always merges all input and overlay attributes."),
    )
    reject_if_set(
        "analysis.Intersect cluster_tolerance", bound.get("cluster_tolerance"),
        reason="cluster tolerance is not modelled by overlay.intersect.",
    )
    reject_token(
        "analysis.Intersect output_type", bound.get("output_type"),
        spec=(("INPUT",), "overlay.intersect preserves the intersection geometry type."),
    )
    first, second = extract_two_layers(bound.get("in_features"), tool="analysis.Intersect")
    reserve_output(bound.get("out_feature_class"), session=session, projected=projected)
    _bind_two_collections((("input", first), ("overlay", second)), session=session, projected=projected)


def project_union(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_token(
        "analysis.Union join_attributes", bound.get("join_attributes"),
        spec=(("ALL",), "overlay.union always carries input and merged overlay attributes."),
    )
    reject_if_set(
        "analysis.Union cluster_tolerance", bound.get("cluster_tolerance"),
        reason="cluster tolerance is not modelled by overlay.union.",
    )
    reject_flag("analysis.Union gaps", bound.get("gaps"), expected=("true", "GAPS", "NO_GAPS"))
    first, second = extract_two_layers(bound.get("in_features"), tool="analysis.Union")
    reserve_output(bound.get("out_feature_class"), session=session, projected=projected)
    _bind_two_collections((("input", first), ("overlay", second)), session=session, projected=projected)


def project_erase(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_if_set(
        "analysis.Erase cluster_tolerance", bound.get("cluster_tolerance"),
        reason="cluster tolerance is not modelled by overlay.erase.",
    )
    reserve_output(bound.get("out_feature_class"), session=session, projected=projected)
    _bind_two_collections(
        (("input", bound.get("in_features")), ("erase", bound.get("erase_features"))),
        session=session,
        projected=projected,
    )


def project_near(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_flag("analysis.Near location", bound.get("location"), expected=("false", "LOCATION", "NO_LOCATION"))
    reject_flag("analysis.Near angle", bound.get("angle"), expected=("false", "ANGLE", "NO_ANGLE"))
    reject_token(
        "analysis.Near method", bound.get("method"),
        spec=(("PLANAR",), "proximity.near computes planar CRS-unit distances; GEODESIC is not modelled."),
    )
    reject_if_set(
        "analysis.Near field_names", bound.get("field_names"),
        reason="proximity.near always writes NEAR_FID and NEAR_DIST.",
    )
    reject_if_set(
        "analysis.Near distance_unit", bound.get("distance_unit"),
        reason="proximity.near computes planar CRS-unit distances without unit conversion.",
    )
    radius = _parse_near_radius(bound.get("search_radius"))
    in_target = bound.get("in_features")
    near_source = extract_single_source(bound.get("near_features"), tool="analysis.Near")
    _bind_two_collections((("input", in_target), ("near", near_source)), session=session, projected=projected)
    if radius is not None:
        projected.inputs["searchRadius"] = radius
        projected.audit_inputs["searchRadius"] = radius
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
    "audit_collection_tag",
    "extract_single_source",
    "extract_two_layers",
    "reject_flag",
    "reject_if_set",
    "reject_token",
    "reserve_output",
]
