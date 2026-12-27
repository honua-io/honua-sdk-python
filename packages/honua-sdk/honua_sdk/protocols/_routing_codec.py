"""Pure request form builders and response parsers for Honua routing (NAServer)."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

from ._base import JsonObject, _bool_text
from ._routing_models import (
    ClosestFacilityOptions,
    DirectionStep,
    HonuaRoutingError,
    LocationAllocationOptions,
    OdCostMatrixEntry,
    OdCostMatrixOptions,
    OdCostMatrixResult,
    RouteBarrier,
    RouteDirections,
    RouteSolveOptions,
    RouteSolveResult,
    RouteStop,
    RoutingServiceInfo,
    ServiceAreaOptions,
    ServiceAreaPolygon,
    ServiceAreaResult,
    SolvedRoute,
    SolverMessage,
)

_MIN_ROUTE_STOPS = 2
_COORD_PAIR_LEN = 2

_TRAVEL_DIRECTION_WIRE: Mapping[str, str] = {
    "from_facility": "esriNATravelDirectionFromFacility",
    "to_facility": "esriNATravelDirectionToFacility",
    "esriNATravelDirectionFromFacility": "esriNATravelDirectionFromFacility",
    "esriNATravelDirectionToFacility": "esriNATravelDirectionToFacility",
}
_OD_OUTPUT_WIRE: Mapping[str, str] = {
    "no_lines": "esriNAODOutputNoLines",
    "straight_lines": "esriNAODOutputStraightLines",
    "esriNAODOutputNoLines": "esriNAODOutputNoLines",
    "esriNAODOutputStraightLines": "esriNAODOutputStraightLines",
}


def _normalize_stop(point: RouteStop | tuple[float, float], label: str) -> RouteStop:
    if isinstance(point, RouteStop):
        stop = point
    elif isinstance(point, tuple) and len(point) == _COORD_PAIR_LEN:
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in point):
            raise HonuaRoutingError(f"{label} coordinates must be finite numbers.")
        stop = RouteStop(float(point[0]), float(point[1]))
    else:
        raise HonuaRoutingError(f"{label} entries must be RouteStop or (x, y) tuples.")
    if (
        isinstance(stop.x, bool)
        or isinstance(stop.y, bool)
        or not isinstance(stop.x, (int, float))
        or not isinstance(stop.y, (int, float))
        or not (math.isfinite(stop.x) and math.isfinite(stop.y))
    ):
        raise HonuaRoutingError(f"{label} coordinates must be finite numbers.")
    return stop


def _serialize_points_feature_set(
    points: Sequence[RouteStop | tuple[float, float]], label: str, srid: int | None
) -> str:
    features = []
    for raw in points:
        stop = _normalize_stop(raw, label)
        geom: dict[str, Any] = {"x": stop.x, "y": stop.y}
        if srid is not None:
            geom["spatialReference"] = {"wkid": srid}
        features.append({"geometry": geom, "attributes": {"Name": stop.name} if stop.name is not None else {}})
    payload: dict[str, Any] = {"features": features}
    if srid is not None:
        payload["spatialReference"] = {"wkid": srid}
    return json.dumps(payload, separators=(",", ":"))


def _validate_srid(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HonuaRoutingError(f"{field_name} must be a positive integer WKID.")
    return value


def _apply_barriers(form: dict[str, str], barriers: Sequence[RouteBarrier], in_sr: int | None) -> None:
    grouped: dict[str, list[dict[str, Any]]] = {"point": [], "line": [], "polygon": []}
    for barrier in barriers:
        if barrier.kind not in grouped:
            raise HonuaRoutingError(f"Unsupported barrier kind: {barrier.kind!r}.")
        grouped[barrier.kind].append({"geometry": dict(barrier.geometry)})
    for kind, param in (("point", "barriers"), ("line", "polylineBarriers"), ("polygon", "polygonBarriers")):
        if grouped[kind]:
            fs: dict[str, Any] = {"features": grouped[kind]}
            if in_sr is not None:
                fs["spatialReference"] = {"wkid": in_sr}
            form[param] = json.dumps(fs, separators=(",", ":"))


def _apply_common_options(
    form: dict[str, str],
    opts: (
        RouteSolveOptions
        | ServiceAreaOptions
        | OdCostMatrixOptions
        | ClosestFacilityOptions
        | LocationAllocationOptions
    ),
) -> dict[str, str]:
    form["outSR"] = str(_validate_srid(opts.out_sr, "out_sr"))
    if opts.in_sr is not None:
        form["inSR"] = str(_validate_srid(opts.in_sr, "in_sr"))
    if opts.travel_mode is not None:
        if isinstance(opts.travel_mode, str):
            if not opts.travel_mode.strip():
                raise HonuaRoutingError("travel_mode must not be empty.")
            form["travelMode"] = opts.travel_mode.strip()
        elif isinstance(opts.travel_mode, Mapping):
            form["travelMode"] = json.dumps(dict(opts.travel_mode), separators=(",", ":"))
        else:
            raise HonuaRoutingError("travel_mode must be a string or mapping.")
    _apply_barriers(form, opts.barriers, opts.in_sr)
    if opts.extra_params:
        for key, val in opts.extra_params.items():
            encoded = json.dumps(val, separators=(",", ":")) if isinstance(val, (Mapping, list, tuple)) else str(val)
            form[str(key)] = encoded
    return form


def build_route_solve_form(
    stops: Sequence[RouteStop | tuple[float, float]], options: RouteSolveOptions | None
) -> dict[str, str]:
    if len(stops) < _MIN_ROUTE_STOPS:
        raise HonuaRoutingError("At least two stops are required to solve a route.")
    opts = options or RouteSolveOptions()
    return _apply_common_options(
        {
            "f": "json",
            "stops": _serialize_points_feature_set(stops, "stops", opts.in_sr),
            "returnRoutes": _bool_text(opts.return_routes),
            "returnDirections": _bool_text(opts.return_directions),
        },
        opts,
    )


def build_service_area_form(
    facilities: Sequence[RouteStop | tuple[float, float]],
    breaks: Sequence[float],
    options: ServiceAreaOptions | None,
) -> dict[str, str]:
    if not facilities:
        raise HonuaRoutingError("At least one facility point is required to solve a service area.")
    invalid_break = any(
        isinstance(b, bool) or not isinstance(b, (int, float)) or not math.isfinite(b) or b <= 0 for b in breaks
    )
    if not breaks or invalid_break:
        raise HonuaRoutingError("breaks must contain one or more positive finite numbers.")
    opts = options or ServiceAreaOptions()
    direction = _TRAVEL_DIRECTION_WIRE.get(opts.travel_direction)
    if direction is None:
        raise HonuaRoutingError(f"Unsupported travel_direction: {opts.travel_direction!r}.")
    return _apply_common_options(
        {
            "f": "json",
            "facilities": _serialize_points_feature_set(facilities, "facilities", opts.in_sr),
            "defaultBreaks": ",".join(str(b) for b in breaks),
            "travelDirection": direction,
        },
        opts,
    )


def build_od_matrix_form(
    origins: Sequence[RouteStop | tuple[float, float]],
    destinations: Sequence[RouteStop | tuple[float, float]],
    options: OdCostMatrixOptions | None,
) -> dict[str, str]:
    if not origins or not destinations:
        raise HonuaRoutingError("At least one origin and one destination are required for an OD cost matrix.")
    opts = options or OdCostMatrixOptions()
    output_wire = _OD_OUTPUT_WIRE.get(opts.output_type)
    if output_wire is None:
        raise HonuaRoutingError(f"Unsupported output_type: {opts.output_type!r}.")
    form = {
        "f": "json",
        "origins": _serialize_points_feature_set(origins, "origins", opts.in_sr),
        "destinations": _serialize_points_feature_set(destinations, "destinations", opts.in_sr),
        "outputType": output_wire,
    }
    if opts.cutoff is not None:
        if (
            isinstance(opts.cutoff, bool)
            or not isinstance(opts.cutoff, (int, float))
            or not math.isfinite(opts.cutoff)
            or opts.cutoff <= 0
        ):
            raise HonuaRoutingError("cutoff must be a positive finite number.")
        form["defaultCutoff"] = str(opts.cutoff)
    if opts.target_destination_count is not None:
        if (
            isinstance(opts.target_destination_count, bool)
            or not isinstance(opts.target_destination_count, int)
            or opts.target_destination_count <= 0
        ):
            raise HonuaRoutingError("target_destination_count must be a positive integer.")
        form["defaultTargetDestinationCount"] = str(opts.target_destination_count)
    return _apply_common_options(form, opts)


def _cost(value: Any) -> float | None:
    """A length, a time or a break; ``None`` when the server gives none, which is not the same as zero."""
    return (
        float(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        else None
    )


def _rank(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _int(value: Any) -> int:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0


def _is_finite_real(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _coord_parts(raw_parts: Any) -> tuple[tuple[tuple[float, ...], ...], ...]:
    if not isinstance(raw_parts, list):
        return ()
    parts: list[tuple[tuple[float, ...], ...]] = []
    for part in raw_parts:
        if not isinstance(part, list):
            continue
        coords = tuple(
            tuple(float(v) for v in pt)
            for pt in part
            if isinstance(pt, list) and pt and all(_is_finite_real(v) for v in pt)
        )
        parts.append(coords)
    return tuple(parts)


def _parse_messages(raw: Mapping[str, Any]) -> tuple[SolverMessage, ...]:
    items = raw.get("messages")
    if not isinstance(items, list):
        return ()
    return tuple(
        SolverMessage(_int(m.get("type")), str(m.get("description", "")))
        for m in items
        if isinstance(m, Mapping)
    )


def _as_map(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _parse_directions(raw: Mapping[str, Any]) -> tuple[RouteDirections, ...]:
    parsed: list[RouteDirections] = []
    for entry in _as_list(raw.get("directions")):
        if not isinstance(entry, Mapping):
            continue
        summary = _as_map(entry.get("summary"))
        steps = tuple(
            DirectionStep(
                str(a.get("text", "")),
                _cost(a.get("length")),
                _cost(a.get("time")),
                str(a.get("maneuverType", "")),
            )
            for f in _as_list(entry.get("features"))
            if isinstance(f, Mapping) and isinstance((a := f.get("attributes")), Mapping)
        )
        parsed.append(
            RouteDirections(
                _int(entry.get("routeId")),
                str(entry.get("routeName", "")),
                _cost(summary.get("totalLength")),
                _cost(summary.get("totalTime")),
                _cost(summary.get("totalDriveTime")),
                steps,
            )
        )
    return tuple(parsed)


def parse_route_solve(raw: JsonObject) -> RouteSolveResult:
    fs = _as_map(raw.get("routes"))
    sr_raw = fs.get("spatialReference")
    sr = sr_raw if isinstance(sr_raw, Mapping) else None
    routes = []
    for feat in _as_list(fs.get("features")):
        if not isinstance(feat, Mapping):
            continue
        attrs, geom = _as_map(feat.get("attributes")), _as_map(feat.get("geometry"))
        gsr_raw = geom.get("spatialReference")
        gsr = gsr_raw if isinstance(gsr_raw, Mapping) else sr
        routes.append(
            SolvedRoute(
                str(attrs.get("Name", "")),
                _cost(attrs.get("Total_Length")),
                _cost(attrs.get("Total_TravelTime")),
                _coord_parts(geom.get("paths")),
                dict(gsr) if gsr else None,
            )
        )
    return RouteSolveResult(tuple(routes), _parse_directions(raw), _parse_messages(raw), raw)


def parse_service_area(raw: JsonObject) -> ServiceAreaResult:
    fs = _as_map(raw.get("saPolygons"))
    sr_raw = fs.get("spatialReference")
    sr = sr_raw if isinstance(sr_raw, Mapping) else None
    polygons = []
    for feat in _as_list(fs.get("features")):
        if not isinstance(feat, Mapping):
            continue
        attrs, geom = _as_map(feat.get("attributes")), _as_map(feat.get("geometry"))
        gsr_raw = geom.get("spatialReference")
        gsr = gsr_raw if isinstance(gsr_raw, Mapping) else sr
        polygons.append(
            ServiceAreaPolygon(
                _int(attrs.get("ObjectID")),
                _int(attrs.get("FacilityID")),
                str(attrs.get("Name", "")),
                _cost(attrs.get("FromBreak")),
                _cost(attrs.get("ToBreak")),
                _coord_parts(geom.get("rings")),
                dict(gsr) if gsr else None,
            )
        )
    return ServiceAreaResult(tuple(polygons), _parse_messages(raw), raw)


def parse_od_cost_matrix(raw: JsonObject) -> OdCostMatrixResult:
    fs = _as_map(raw.get("odLines"))
    entries = []
    for feat in _as_list(fs.get("features")):
        if not isinstance(feat, Mapping):
            continue
        attrs, geom = _as_map(feat.get("attributes")), _as_map(feat.get("geometry"))
        entries.append(
            OdCostMatrixEntry(
                _int(attrs.get("OriginID")),
                _int(attrs.get("DestinationID")),
                _rank(attrs.get("DestinationRank")),
                _cost(attrs.get("Total_Time")),
                _cost(attrs.get("Total_Distance")),
                _coord_parts(geom.get("paths")),
            )
        )
    return OdCostMatrixResult(tuple(entries), _parse_messages(raw), raw)


def parse_service_info(raw: JsonObject) -> RoutingServiceInfo:
    def _names(key: str) -> tuple[str, ...]:
        val = raw.get(key)
        return tuple(str(v) for v in val) if isinstance(val, list) else ()

    return RoutingServiceInfo(
        str(raw.get("serviceDescription", "")),
        _names("routeLayers"),
        _names("serviceAreaLayers"),
        _names("closestFacilityLayers"),
        _names("odCostMatrixLayers"),
        _names("locationAllocationLayers"),
        raw,
    )
