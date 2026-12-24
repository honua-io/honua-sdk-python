"""Request form builder and response parser for NAServer closest-facility solves."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from ._base import JsonObject, _bool_text
from ._routing_codec import (
    _TRAVEL_DIRECTION_WIRE,
    _apply_common_options,
    _as_list,
    _as_map,
    _coord_parts,
    _cost,
    _int,
    _parse_directions,
    _parse_messages,
    _rank,
    _serialize_points_feature_set,
)
from ._routing_models import (
    ClosestFacilityOptions,
    ClosestFacilityResult,
    ClosestFacilityRoute,
    HonuaRoutingError,
    RouteStop,
)


def build_closest_facility_form(
    incidents: Sequence[RouteStop | tuple[float, float]],
    facilities: Sequence[RouteStop | tuple[float, float]],
    options: ClosestFacilityOptions | None,
) -> dict[str, str]:
    """Build the form payload for ``NAServer/ClosestFacility/solveClosestFacility``."""
    if not incidents:
        raise HonuaRoutingError("At least one incident point is required to solve closest facility.")
    if not facilities:
        raise HonuaRoutingError("At least one facility point is required to solve closest facility.")

    opts = options or ClosestFacilityOptions()
    target_count = opts.target_facility_count
    if isinstance(target_count, bool) or not isinstance(target_count, int) or target_count <= 0:
        raise HonuaRoutingError("target_facility_count must be a positive integer.")

    direction = _TRAVEL_DIRECTION_WIRE.get(opts.travel_direction)
    if direction is None:
        raise HonuaRoutingError(f"Unsupported travel_direction: {opts.travel_direction!r}.")

    form: dict[str, str] = {
        "f": "json",
        "incidents": _serialize_points_feature_set(incidents, "incidents", opts.in_sr),
        "facilities": _serialize_points_feature_set(facilities, "facilities", opts.in_sr),
        "defaultTargetFacilityCount": str(target_count),
        "travelDirection": direction,
        "returnDirections": _bool_text(opts.return_directions),
    }
    if opts.cutoff is not None:
        cutoff = opts.cutoff
        if isinstance(cutoff, bool) or not isinstance(cutoff, (int, float)) or not math.isfinite(cutoff) or cutoff <= 0:
            raise HonuaRoutingError("cutoff must be a positive finite number.")
        form["defaultCutoff"] = str(cutoff)
    return _apply_common_options(form, opts)


def parse_closest_facility(raw: JsonObject) -> ClosestFacilityResult:
    """Parse the JSON response of ``NAServer/ClosestFacility/solveClosestFacility``."""
    fs = _as_map(raw.get("routes"))
    sr_raw = fs.get("spatialReference")
    sr = sr_raw if isinstance(sr_raw, Mapping) else None
    routes: list[ClosestFacilityRoute] = []
    for feat in _as_list(fs.get("features")):
        if not isinstance(feat, Mapping):
            continue
        attrs, geom = _as_map(feat.get("attributes")), _as_map(feat.get("geometry"))
        gsr_raw = geom.get("spatialReference")
        gsr = gsr_raw if isinstance(gsr_raw, Mapping) else sr
        routes.append(
            ClosestFacilityRoute(
                name=str(attrs.get("Name", "")),
                incident_id=_int(attrs.get("IncidentID")),
                facility_id=_int(attrs.get("FacilityID")),
                facility_rank=_rank(attrs.get("FacilityRank")),
                total_length_meters=_cost(attrs.get("Total_Length")),
                total_travel_time_minutes=_cost(attrs.get("Total_TravelTime")),
                paths=_coord_parts(geom.get("paths")),
                spatial_reference=dict(gsr) if gsr else None,
            )
        )
    return ClosestFacilityResult(tuple(routes), _parse_directions(raw), _parse_messages(raw), raw)
