"""Data models and errors for Honua network routing (NAServer)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaError

from ._base import JsonObject, Params

RouteBarrierKind = Literal["point", "line", "polygon"]
ServiceAreaDirection = Literal["from_facility", "to_facility"]
ClosestFacilityDirection = Literal["to_facility", "from_facility"]
OdMatrixOutputType = Literal["no_lines", "straight_lines"]
LocationAllocationProblemType = Literal["minimize_impedance", "maximize_coverage", "minimize_facilities"]


class HonuaRoutingError(HonuaError):
    """Typed client-boundary validation or response failure for routing operations."""


@dataclass(frozen=True, slots=True)
class RouteStop:
    """One routing stop, facility, origin, or destination point."""

    x: float
    y: float
    name: str | None = None


@dataclass(frozen=True, slots=True)
class DemandPoint:
    """One weighted demand point for ``NAServer/LocationAllocation/solveLocationAllocation``."""

    x: float
    y: float
    weight: float = 1.0
    name: str | None = None


@dataclass(frozen=True, slots=True)
class RouteBarrier:
    """Point, polyline, or polygon barrier excluded from network traversal."""

    kind: RouteBarrierKind
    geometry: Mapping[str, Any]


@print_without_credentials
@dataclass(frozen=True, slots=True)
class RouteSolveOptions:
    """Optional parameters for ``NAServer/Route/solve``."""

    travel_mode: str | Mapping[str, Any] | None = None
    barriers: tuple[RouteBarrier, ...] | Sequence[RouteBarrier] = ()
    return_routes: bool = True
    return_directions: bool = False
    in_sr: int | None = None
    out_sr: int = 4326
    extra_params: Params = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ServiceAreaOptions:
    """Optional parameters for ``NAServer/ServiceArea/solveServiceArea``."""

    travel_direction: ServiceAreaDirection = "from_facility"
    travel_mode: str | Mapping[str, Any] | None = None
    barriers: tuple[RouteBarrier, ...] | Sequence[RouteBarrier] = ()
    in_sr: int | None = None
    out_sr: int = 4326
    extra_params: Params = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class OdCostMatrixOptions:
    """Optional parameters for ``NAServer/ODCostMatrix/solveODCostMatrix``."""

    cutoff: float | None = None
    target_destination_count: int | None = None
    output_type: OdMatrixOutputType = "no_lines"
    travel_mode: str | Mapping[str, Any] | None = None
    barriers: tuple[RouteBarrier, ...] | Sequence[RouteBarrier] = ()
    in_sr: int | None = None
    out_sr: int = 4326
    extra_params: Params = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ClosestFacilityOptions:
    """Optional parameters for ``NAServer/ClosestFacility/solveClosestFacility``."""

    target_facility_count: int = 1
    cutoff: float | None = None
    travel_direction: ClosestFacilityDirection = "to_facility"
    return_directions: bool = False
    travel_mode: str | Mapping[str, Any] | None = None
    barriers: tuple[RouteBarrier, ...] | Sequence[RouteBarrier] = ()
    in_sr: int | None = None
    out_sr: int = 4326
    extra_params: Params = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class LocationAllocationOptions:
    """Optional parameters for ``NAServer/LocationAllocation/solveLocationAllocation``."""

    problem_type: LocationAllocationProblemType = "minimize_impedance"
    facilities_to_find: int = 1
    cutoff: float | None = None
    travel_mode: str | Mapping[str, Any] | None = None
    barriers: tuple[RouteBarrier, ...] | Sequence[RouteBarrier] = ()
    in_sr: int | None = None
    out_sr: int = 4326
    extra_params: Params = None


@dataclass(frozen=True, slots=True)
class SolverMessage:
    """Diagnostic message emitted by the routing solver."""

    message_type: int
    description: str


@dataclass(frozen=True, slots=True)
class DirectionStep:
    """One turn-by-turn navigation instruction.

    A length, a time, a break or a rank that the server does not give is ``None``.
    """

    text: str
    length_meters: float | None
    time_minutes: float | None
    maneuver_type: str = ""


@dataclass(frozen=True, slots=True)
class RouteDirections:
    """Turn-by-turn directions paired to one solved route.

    A length, a time, a break or a rank that the server does not give is ``None``.
    """

    route_id: int
    route_name: str
    total_length_meters: float | None
    total_time_minutes: float | None
    total_drive_time_minutes: float | None
    steps: tuple[DirectionStep, ...]


@dataclass(frozen=True, slots=True)
class SolvedRoute:
    """One solved polyline route feature with total length and travel time.

    A length, a time, a break or a rank that the server does not give is ``None``.
    """

    name: str
    total_length_meters: float | None
    total_travel_time_minutes: float | None
    paths: tuple[tuple[tuple[float, ...], ...], ...]
    spatial_reference: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class RouteSolveResult:
    """Typed result of ``NAServer/Route/solve``."""

    routes: tuple[SolvedRoute, ...]
    directions: tuple[RouteDirections, ...]
    messages: tuple[SolverMessage, ...]
    raw: JsonObject = field(repr=False)

    @property
    def total_length_meters(self) -> float | None:
        return self.routes[0].total_length_meters if self.routes else None

    @property
    def total_travel_time_minutes(self) -> float | None:
        return self.routes[0].total_travel_time_minutes if self.routes else None


@dataclass(frozen=True, slots=True)
class ServiceAreaPolygon:
    """One isochrone / service-area coverage polygon feature.

    A length, a time, a break or a rank that the server does not give is ``None``.
    """

    object_id: int
    facility_id: int
    name: str
    from_break: float | None
    to_break: float | None
    rings: tuple[tuple[tuple[float, ...], ...], ...]
    spatial_reference: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ServiceAreaResult:
    """Typed result of ``NAServer/ServiceArea/solveServiceArea``."""

    polygons: tuple[ServiceAreaPolygon, ...]
    messages: tuple[SolverMessage, ...]
    raw: JsonObject = field(repr=False)


@dataclass(frozen=True, slots=True)
class OdCostMatrixEntry:
    """One origin-destination cost cell from ``solveODCostMatrix``.

    A length, a time, a break or a rank that the server does not give is ``None``.
    """

    origin_id: int
    destination_id: int
    destination_rank: int | None
    total_time_minutes: float | None
    total_distance_meters: float | None
    paths: tuple[tuple[tuple[float, ...], ...], ...] = ()


@dataclass(frozen=True, slots=True)
class OdCostMatrixResult:
    """Typed result of ``NAServer/ODCostMatrix/solveODCostMatrix``."""

    entries: tuple[OdCostMatrixEntry, ...]
    messages: tuple[SolverMessage, ...]
    raw: JsonObject = field(repr=False)


@dataclass(frozen=True, slots=True)
class ClosestFacilityRoute:
    """One ranked incident-to-facility route from ``solveClosestFacility``.

    A length, a time, a break or a rank that the server does not give is ``None``.
    """

    name: str
    incident_id: int
    facility_id: int
    facility_rank: int | None
    total_length_meters: float | None
    total_travel_time_minutes: float | None
    paths: tuple[tuple[tuple[float, ...], ...], ...]
    spatial_reference: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ClosestFacilityResult:
    """Typed result of ``NAServer/ClosestFacility/solveClosestFacility``."""

    routes: tuple[ClosestFacilityRoute, ...]
    directions: tuple[RouteDirections, ...]
    messages: tuple[SolverMessage, ...]
    raw: JsonObject = field(repr=False)


@dataclass(frozen=True, slots=True)
class AllocatedFacility:
    """One chosen facility returned by ``solveLocationAllocation``."""

    facility_id: int
    facility_type: int
    demand_weight: float


@dataclass(frozen=True, slots=True)
class AllocatedDemandPoint:
    """One demand-point assignment returned by ``solveLocationAllocation``."""

    demand_oid: int
    facility_id: int
    weight: float
    allocated_time: float


@dataclass(frozen=True, slots=True)
class LocationAllocationResult:
    """Typed result of ``NAServer/LocationAllocation/solveLocationAllocation``."""

    facilities: tuple[AllocatedFacility, ...]
    demand_points: tuple[AllocatedDemandPoint, ...]
    messages: tuple[SolverMessage, ...]
    raw: JsonObject = field(repr=False)


@dataclass(frozen=True, slots=True)
class RoutingServiceInfo:
    """Service-level NAServer metadata describing supported analysis layers."""

    service_description: str
    route_layers: tuple[str, ...]
    service_area_layers: tuple[str, ...]
    closest_facility_layers: tuple[str, ...]
    od_cost_matrix_layers: tuple[str, ...]
    location_allocation_layers: tuple[str, ...]
    raw: JsonObject = field(repr=False)
