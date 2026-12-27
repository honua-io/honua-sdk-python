"""Request form builder and response parser for NAServer location-allocation solves."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

from ._base import JsonObject
from ._routing_codec import (
    _apply_common_options,
    _as_list,
    _as_map,
    _int,
    _parse_messages,
    _serialize_points_feature_set,
)
from ._routing_models import (
    AllocatedDemandPoint,
    AllocatedFacility,
    DemandPoint,
    HonuaRoutingError,
    LocationAllocationOptions,
    LocationAllocationResult,
    RouteStop,
)

_PROBLEM_TYPE_WIRE: Mapping[str, str] = {
    "minimize_impedance": "esriMFPMinimizeImpedance",
    "maximize_coverage": "esriMFPMaximizeCoverage",
    "minimize_facilities": "esriMFPMinimizeFacilities",
}


def _positive_finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise HonuaRoutingError(f"{label} must be a finite number.")
    as_float = float(value)
    if as_float <= 0:
        raise HonuaRoutingError(f"{label} must be a positive finite number.")
    return as_float


def _serialize_demand_points(
    demand_points: Sequence[DemandPoint | tuple[float, float]],
    in_sr: int | None,
) -> str:
    features: list[dict[str, Any]] = []
    sr = {"wkid": in_sr} if in_sr is not None else None
    for idx, entry in enumerate(demand_points):
        if isinstance(entry, DemandPoint):
            raw_x, raw_y = entry.x, entry.y
            weight = _positive_finite(entry.weight, f"demand_points[{idx}].weight")
            attrs: dict[str, Any] = {"Weight": weight}
            if entry.name is not None:
                attrs["Name"] = entry.name
        else:
            raw_x, raw_y = entry[0], entry[1]
            attrs = {"Weight": 1.0}
        if (
            isinstance(raw_x, bool)
            or isinstance(raw_y, bool)
            or not isinstance(raw_x, (int, float))
            or not isinstance(raw_y, (int, float))
            or not (math.isfinite(raw_x) and math.isfinite(raw_y))
        ):
            raise HonuaRoutingError(f"demand_points[{idx}] coordinates must be finite numbers.")
        x, y = float(raw_x), float(raw_y)
        geom: dict[str, Any] = {"x": x, "y": y}
        if sr is not None:
            geom["spatialReference"] = sr
        features.append({"geometry": geom, "attributes": attrs})
    payload: dict[str, Any] = {"features": features}
    if sr is not None:
        payload["spatialReference"] = sr
    return json.dumps(payload, separators=(",", ":"))


def _float_or_default(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return float(value)


def build_location_allocation_form(
    facilities: Sequence[RouteStop | tuple[float, float]],
    demand_points: Sequence[DemandPoint | tuple[float, float]],
    options: LocationAllocationOptions | None,
) -> dict[str, str]:
    """Build the form payload for ``NAServer/LocationAllocation/solveLocationAllocation``."""
    if not facilities:
        raise HonuaRoutingError("At least one candidate facility point is required.")
    if not demand_points:
        raise HonuaRoutingError("At least one demand point is required.")

    opts = options or LocationAllocationOptions()
    wire_type = _PROBLEM_TYPE_WIRE.get(opts.problem_type)
    if wire_type is None:
        supported = ", ".join(sorted(_PROBLEM_TYPE_WIRE))
        raise HonuaRoutingError(f"Unsupported problem_type {opts.problem_type!r}; expected one of: {supported}.")

    count = opts.facilities_to_find
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        raise HonuaRoutingError("facilities_to_find must be a positive integer.")

    if opts.problem_type == "minimize_facilities" and opts.cutoff is None:
        raise HonuaRoutingError("problem_type='minimize_facilities' requires a positive finite cutoff.")

    form: dict[str, str] = {
        "f": "json",
        "facilities": _serialize_points_feature_set(facilities, "facilities", opts.in_sr),
        "demandPoints": _serialize_demand_points(demand_points, opts.in_sr),
        "problemType": wire_type,
        "numberFacilitiesToFind": str(count),
    }
    if opts.cutoff is not None:
        form["impedanceCutoff"] = str(_positive_finite(opts.cutoff, "cutoff"))
    return _apply_common_options(form, opts)


def parse_location_allocation(raw: JsonObject) -> LocationAllocationResult:
    """Parse the JSON response of ``NAServer/LocationAllocation/solveLocationAllocation``."""
    fac_fs = _as_map(raw.get("facilities"))
    facilities: list[AllocatedFacility] = []
    for feat in _as_list(fac_fs.get("features")):
        if not isinstance(feat, Mapping):
            continue
        attrs = _as_map(feat.get("attributes"))
        facilities.append(
            AllocatedFacility(
                facility_id=_int(attrs.get("FacilityID")),
                facility_type=_int(attrs.get("FacilityType")),
                demand_weight=_float_or_default(attrs.get("DemandWeight")),
            )
        )

    dem_fs = _as_map(raw.get("demandPoints"))
    demand_points: list[AllocatedDemandPoint] = []
    for feat in _as_list(dem_fs.get("features")):
        if not isinstance(feat, Mapping):
            continue
        attrs = _as_map(feat.get("attributes"))
        demand_points.append(
            AllocatedDemandPoint(
                demand_oid=_int(attrs.get("DemandOID")),
                facility_id=_int(attrs.get("FacilityID")),
                weight=_float_or_default(attrs.get("Weight"), 1.0),
                allocated_time=_float_or_default(attrs.get("AllocatedTime"), -1.0),
            )
        )
    return LocationAllocationResult(tuple(facilities), tuple(demand_points), _parse_messages(raw), raw)
