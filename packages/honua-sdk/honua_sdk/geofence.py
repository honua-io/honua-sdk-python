"""Ergonomic geofencing helpers: GeoJSON-to-WKT conversion, rule specs, and local GeofenceMonitor."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from ._masked_printing import print_without_credentials

TransitionKind = Literal["enter", "exit", "dwell"]
PolygonRings = tuple[tuple[tuple[float, float], ...], ...]
MultiPolygonRings = tuple[PolygonRings, ...]
_MIN_COORD_LEN = 2
_MIN_OPEN_RING = 3
_MIN_CLOSED_RING = 4


def _extract_geo_mapping(geometry: Any) -> Mapping[str, Any]:
    if isinstance(geometry, Mapping):
        if geometry.get("type") == "Feature":
            inner = geometry.get("geometry")
            if isinstance(inner, Mapping):
                return inner
            raise ValueError("GeoJSON Feature has no polygon geometry.")
        return geometry
    geo_interface = getattr(geometry, "__geo_interface__", None)
    if isinstance(geo_interface, Mapping):
        return _extract_geo_mapping(geo_interface)
    raise TypeError("Geofence geometry must be a GeoJSON mapping or expose __geo_interface__.")


def _point_pair(coord: Any) -> tuple[float, float]:
    if not isinstance(coord, Sequence) or isinstance(coord, (str, bytes)) or len(coord) < _MIN_COORD_LEN:
        raise ValueError(f"Coordinate must be a sequence of at least 2 numbers; got {coord!r}.")
    x, y = coord[0], coord[1]
    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        raise ValueError(f"Coordinate values must be finite numbers; got {coord!r}.")
    try:
        fx, fy = float(x), float(y)
    except OverflowError:
        raise ValueError(f"Coordinate values must be finite numbers; got {coord!r}.") from None
    if not (math.isfinite(fx) and math.isfinite(fy)):
        raise ValueError(f"Coordinate values must be finite numbers; got {coord!r}.")
    return (fx, fy)


def _close_ring(raw_ring: Any) -> tuple[tuple[float, float], ...]:
    if not isinstance(raw_ring, Sequence) or isinstance(raw_ring, (str, bytes)):
        raise ValueError("Polygon ring must be a sequence of coordinates.")
    points = [_point_pair(coord) for coord in raw_ring]
    if len(points) < _MIN_OPEN_RING:
        raise ValueError("Polygon ring must contain at least 3 positions.")
    if points[0] != points[-1]:
        points.append(points[0])
    if len(points) < _MIN_CLOSED_RING:
        raise ValueError("Closed polygon ring must contain at least 4 positions.")
    return tuple(points)


def _normalize_multipolygon(geometry: Any) -> MultiPolygonRings:
    mapping = _extract_geo_mapping(geometry)
    geom_type = mapping.get("type")
    coords = mapping.get("coordinates")
    if geom_type == "Polygon":
        if not isinstance(coords, Sequence) or isinstance(coords, (str, bytes)) or not coords:
            raise ValueError("Polygon coordinates must be a non-empty sequence of rings.")
        return (tuple(_close_ring(ring) for ring in coords),)
    if geom_type == "MultiPolygon":
        if not isinstance(coords, Sequence) or isinstance(coords, (str, bytes)) or not coords:
            raise ValueError("MultiPolygon coordinates must be a non-empty sequence of polygons.")
        polygons: list[PolygonRings] = []
        for poly in coords:
            if not isinstance(poly, Sequence) or isinstance(poly, (str, bytes)) or not poly:
                raise ValueError("Each polygon in a MultiPolygon must be a non-empty sequence of rings.")
            polygons.append(tuple(_close_ring(ring) for ring in poly))
        return tuple(polygons)
    raise ValueError(f"Geofence geometry must be Polygon or MultiPolygon; got {geom_type!r}.")


def _format_ring_wkt(ring: tuple[tuple[float, float], ...]) -> str:
    return "(" + ", ".join(f"{x:.15g} {y:.15g}" for x, y in ring) + ")"


def _format_polygon_wkt(polygon: PolygonRings) -> str:
    return "(" + ", ".join(_format_ring_wkt(ring) for ring in polygon) + ")"


def geometry_to_wkt(geometry: Any) -> str:
    """Convert a GeoJSON or ``__geo_interface__`` Polygon/MultiPolygon to WKT."""
    polygons = _normalize_multipolygon(geometry)
    if len(polygons) == 1:
        return f"POLYGON {_format_polygon_wkt(polygons[0])}"
    return "MULTIPOLYGON (" + ", ".join(_format_polygon_wkt(poly) for poly in polygons) + ")"


@print_without_credentials
@dataclass(frozen=True, slots=True)
class GeofenceZoneSpec:
    """Serializable geofence zone payload compatible with ``honua_admin.AlertsClient.create_zone``."""

    service_id: str
    zone_name: str
    wkt: str
    srid: int = 4326
    metadata: Mapping[str, str | None] = field(default_factory=dict)
    is_active: bool = True

    @classmethod
    def from_geometry(
        cls,
        service_id: str,
        zone_name: str,
        geometry: Any,
        **options: Any,
    ) -> GeofenceZoneSpec:
        """Build a zone payload from any GeoJSON or ``__geo_interface__`` polygon."""
        srid = int(options.pop("srid", 4326))
        metadata = options.pop("metadata", None)
        is_active = bool(options.pop("is_active", True))
        if options:
            unexpected = sorted(options)[0]
            raise TypeError(f"from_geometry() got an unexpected keyword argument {unexpected!r}")
        return cls(
            service_id=service_id,
            zone_name=zone_name,
            wkt=geometry_to_wkt(geometry),
            srid=srid,
            metadata=dict(metadata) if metadata is not None else {},
            is_active=is_active,
        )

    def to_request_dict(self) -> dict[str, Any]:
        """Return the camelCase JSON payload expected by ``/api/v1/admin/alerts/zones``."""
        return {
            "serviceId": self.service_id,
            "zoneName": self.zone_name,
            "wkt": self.wkt,
            "srid": self.srid,
            "metadata": dict(self.metadata),
            "isActive": self.is_active,
        }


@print_without_credentials
@dataclass(frozen=True, slots=True)
class GeofenceRuleSpec:
    """Typed fluent builder output compatible with ``honua_admin.AlertsClient.create_rule``."""

    service_id: str
    layer_id: int
    rule_name: str
    trigger_type: str
    zone_id: int | None = None
    conditions_json: str = "{}"
    cooldown_seconds: int = 0
    severity: str = "warning"
    channels: tuple[str, ...] = ()
    is_active: bool = True

    @classmethod
    def enter(cls, target: tuple[str, int, str], *, zone_id: int | None = None, **options: Any) -> GeofenceRuleSpec:
        """Build an ``alerts.enter`` rule for ``(service_id, layer_id, rule_name)``."""
        return cls._build(target, ("geofence_enter", zone_id, {}), options)

    @classmethod
    def exit(cls, target: tuple[str, int, str], *, zone_id: int | None = None, **options: Any) -> GeofenceRuleSpec:
        """Build an ``alerts.exit`` rule for ``(service_id, layer_id, rule_name)``."""
        return cls._build(target, ("geofence_exit", zone_id, {}), options)

    @classmethod
    def dwell(
        cls,
        target: tuple[str, int, str],
        dwell_seconds: float,
        *,
        zone_id: int | None = None,
        **options: Any,
    ) -> GeofenceRuleSpec:
        """Build a dwell rule firing after ``dwell_seconds`` inside the zone."""
        if not math.isfinite(dwell_seconds) or dwell_seconds <= 0:
            raise ValueError("dwell_seconds must be a positive finite number.")
        return cls._build(target, ("geofence_dwell", zone_id, {"dwellSeconds": float(dwell_seconds)}), options)

    @classmethod
    def _build(
        cls,
        target: tuple[str, int, str],
        rule_spec: tuple[str, int | None, Mapping[str, Any]],
        options: Mapping[str, Any],
    ) -> GeofenceRuleSpec:
        service_id, layer_id, rule_name = target
        trigger_type, zone_id, conditions = rule_spec
        allowed = {"cooldown_seconds", "severity", "channels", "is_active"}
        unexpected = sorted(set(options) - allowed)
        if unexpected:
            raise TypeError(f"GeofenceRuleSpec got an unexpected keyword argument {unexpected[0]!r}")
        return cls(
            service_id=service_id,
            layer_id=layer_id,
            rule_name=rule_name,
            trigger_type=trigger_type,
            zone_id=zone_id,
            conditions_json=json.dumps(dict(conditions), separators=(",", ":")),
            cooldown_seconds=int(options.get("cooldown_seconds", 0)),
            severity=str(options.get("severity", "warning")),
            channels=tuple(options.get("channels", ())),
            is_active=bool(options.get("is_active", True)),
        )

    def to_request_dict(self) -> dict[str, Any]:
        """Return the camelCase JSON payload expected by ``/api/v1/admin/alerts/rules``."""
        payload: dict[str, Any] = {
            "serviceId": self.service_id,
            "layerId": self.layer_id,
            "ruleName": self.rule_name,
            "triggerType": self.trigger_type,
            "conditionsJson": self.conditions_json,
            "cooldownSeconds": self.cooldown_seconds,
            "severity": self.severity,
            "channels": list(self.channels),
            "isActive": self.is_active,
        }
        if self.zone_id is not None:
            payload["zoneId"] = self.zone_id
        return payload


@dataclass(frozen=True, slots=True)
class GeofenceTransition:
    """State transition emitted by :class:`GeofenceMonitor`."""

    entity_id: str
    zone_id: str
    kind: TransitionKind
    timestamp: float
    point: tuple[float, float]


def _point_in_ring(x: float, y: float, ring: tuple[tuple[float, float], ...]) -> bool:
    inside = False
    for index in range(len(ring) - 1):
        x1, y1 = ring[index]
        x2, y2 = ring[index + 1]
        if (y1 > y) != (y2 > y):
            x_intersect = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_intersect:
                inside = not inside
    return inside


def _point_in_multipolygon(point: tuple[float, float], polygons: MultiPolygonRings) -> bool:
    x, y = point
    for polygon in polygons:
        outer, *holes = polygon
        if _point_in_ring(x, y, outer) and not any(_point_in_ring(x, y, hole) for hole in holes):
            return True
    return False


@dataclass(slots=True)
class _EntityZoneState:
    inside: bool = False
    entered_at: float | None = None
    dwell_emitted: bool = False
    consecutive_hits: int = 0
    consecutive_misses: int = 0


class GeofenceMonitor:
    """Stateful in-process point-in-polygon monitor with hysteresis and dwell timers.

    Uses pure-Python ray casting so it runs with zero optional dependencies on
    edge or offline pipelines.
    """

    def __init__(
        self,
        zones: Mapping[str, Any] | None = None,
        *,
        dwell_seconds: float | None = None,
        hysteresis_count: int = 1,
    ) -> None:
        if hysteresis_count < 1:
            raise ValueError("hysteresis_count must be >= 1.")
        if dwell_seconds is not None and (not math.isfinite(dwell_seconds) or dwell_seconds < 0):
            raise ValueError("dwell_seconds must be a non-negative finite number or None.")
        self._dwell_seconds = dwell_seconds
        self._hysteresis_count = hysteresis_count
        self._zones: dict[str, MultiPolygonRings] = {}
        self._states: dict[tuple[str, str], _EntityZoneState] = {}
        for zone_id, geometry in (zones or {}).items():
            self.add_zone(zone_id, geometry)

    def add_zone(self, zone_id: str, geometry: Any) -> None:
        """Register or replace a polygon/multipolygon geofence zone."""
        self._zones[zone_id] = _normalize_multipolygon(geometry)

    def remove_zone(self, zone_id: str) -> None:
        """Remove a geofence zone and drop its tracked entity states."""
        self._zones.pop(zone_id, None)
        for key in [k for k in self._states if k[1] == zone_id]:
            del self._states[key]

    def zone_ids(self) -> tuple[str, ...]:
        """Return registered zone identifiers."""
        return tuple(self._zones)

    def update(self, entity_id: str, point: Sequence[float], *, timestamp: float) -> list[GeofenceTransition]:
        """Evaluate one ``(x, y)`` observation synchronously and return emitted transitions."""
        xy = _point_pair(point)
        if not math.isfinite(timestamp):
            raise ValueError("timestamp must be a finite number.")
        events: list[GeofenceTransition] = []
        for zone_id, polygons in self._zones.items():
            event = self._step_zone((entity_id, zone_id), polygons, (xy, timestamp))
            if event is not None:
                events.append(event)
        return events

    async def aupdate(self, entity_id: str, point: Sequence[float], *, timestamp: float) -> list[GeofenceTransition]:
        """Async twin of :meth:`update`."""
        return self.update(entity_id, point, timestamp=timestamp)

    def evaluate_many(
        self,
        observations: Iterable[tuple[str, Sequence[float], float]],
    ) -> list[GeofenceTransition]:
        """Evaluate a sequence of ``(entity_id, point, timestamp)`` observations."""
        events: list[GeofenceTransition] = []
        for entity_id, point, timestamp in observations:
            events.extend(self.update(entity_id, point, timestamp=timestamp))
        return events

    def _step_zone(
        self,
        key: tuple[str, str],
        polygons: MultiPolygonRings,
        observation: tuple[tuple[float, float], float],
    ) -> GeofenceTransition | None:
        entity_id, zone_id = key
        point, timestamp = observation
        state = self._states.setdefault(key, _EntityZoneState())
        inside_now = _point_in_multipolygon(point, polygons)
        if inside_now:
            state.consecutive_hits += 1
            state.consecutive_misses = 0
            if not state.inside and state.consecutive_hits >= self._hysteresis_count:
                state.inside = True
                state.entered_at = timestamp
                state.dwell_emitted = False
                return GeofenceTransition(entity_id, zone_id, "enter", timestamp, point)
            if (
                state.inside
                and not state.dwell_emitted
                and self._dwell_seconds is not None
                and state.entered_at is not None
                and timestamp - state.entered_at >= self._dwell_seconds
            ):
                state.dwell_emitted = True
                return GeofenceTransition(entity_id, zone_id, "dwell", timestamp, point)
            return None
        state.consecutive_misses += 1
        state.consecutive_hits = 0
        if state.inside and state.consecutive_misses >= self._hysteresis_count:
            state.inside = False
            state.entered_at = None
            state.dwell_emitted = False
            return GeofenceTransition(entity_id, zone_id, "exit", timestamp, point)
        return None


__all__ = [
    "GeofenceMonitor",
    "GeofenceRuleSpec",
    "GeofenceTransition",
    "GeofenceZoneSpec",
    "TransitionKind",
    "geometry_to_wkt",
]
