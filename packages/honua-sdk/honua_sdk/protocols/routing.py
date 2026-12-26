"""Network routing (NAServer) protocol clients for Honua Server."""

from __future__ import annotations

from collections.abc import Sequence

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest, client_base_url
from honua_sdk._http import encode_path_segment
from honua_sdk.models import ServiceAddress

from ._base import JsonObject, _AsyncProtocol, _service_path, _SyncProtocol
from ._routing_codec import (
    build_od_matrix_form,
    build_route_solve_form,
    build_service_area_form,
    parse_od_cost_matrix,
    parse_route_solve,
    parse_service_area,
    parse_service_info,
)
from ._routing_facility import build_closest_facility_form, parse_closest_facility
from ._routing_location import build_location_allocation_form, parse_location_allocation
from ._routing_models import (
    AllocatedDemandPoint,
    AllocatedFacility,
    ClosestFacilityDirection,
    ClosestFacilityOptions,
    ClosestFacilityResult,
    ClosestFacilityRoute,
    DemandPoint,
    DirectionStep,
    HonuaRoutingError,
    LocationAllocationOptions,
    LocationAllocationProblemType,
    LocationAllocationResult,
    OdCostMatrixEntry,
    OdCostMatrixOptions,
    OdCostMatrixResult,
    OdMatrixOutputType,
    RouteBarrier,
    RouteBarrierKind,
    RouteDirections,
    RouteSolveOptions,
    RouteSolveResult,
    RouteStop,
    RoutingServiceInfo,
    ServiceAreaDirection,
    ServiceAreaOptions,
    ServiceAreaPolygon,
    ServiceAreaResult,
    SolvedRoute,
    SolverMessage,
)

__all__ = [
    "AllocatedDemandPoint",
    "AllocatedFacility",
    "AsyncRoutingClient",
    "ClosestFacilityDirection",
    "ClosestFacilityOptions",
    "ClosestFacilityResult",
    "ClosestFacilityRoute",
    "DemandPoint",
    "DirectionStep",
    "HonuaRoutingError",
    "LocationAllocationOptions",
    "LocationAllocationProblemType",
    "LocationAllocationResult",
    "OdCostMatrixEntry",
    "OdCostMatrixOptions",
    "OdCostMatrixResult",
    "OdMatrixOutputType",
    "RouteBarrier",
    "RouteBarrierKind",
    "RouteDirections",
    "RouteSolveOptions",
    "RouteSolveResult",
    "RouteStop",
    "RoutingClient",
    "RoutingServiceInfo",
    "ServiceAreaDirection",
    "ServiceAreaOptions",
    "ServiceAreaPolygon",
    "ServiceAreaResult",
    "SolvedRoute",
    "SolverMessage",
]


def _validate_layer_name(layer_name: str) -> str:
    if not isinstance(layer_name, str) or not layer_name.strip():
        raise HonuaRoutingError("layer_name must be a non-empty string.")
    return encode_path_segment(layer_name.strip())


# gen_sync: begin RoutingClient from AsyncRoutingClient
# AUTO-GENERATED from AsyncRoutingClient by scripts/gen_sync.py — do not edit by hand.
class RoutingClient(_SyncProtocol):
    """Synchronous Honua network routing client targeting ``NAServer`` endpoints."""

    def __init__(self, client: SupportsSyncRequest, service_id: str | ServiceAddress = "Routing") -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = _service_path(service_id, "NAServer", str(client_base_url(client)))

    def service_info(self) -> RoutingServiceInfo:
        """Describe the NAServer service and its advertised analysis layers."""
        return parse_service_info(self._json("GET", self.path, params={"f": "json"}))

    def layer_info(self, layer_name: str) -> JsonObject:
        """Fetch metadata for one NAServer analysis layer (e.g. ``Route``)."""
        segment = _validate_layer_name(layer_name)
        return self._json("GET", f"{self.path}/{segment}", params={"f": "json"})

    def solve(
        self,
        stops: Sequence[RouteStop | tuple[float, float]],
        options: RouteSolveOptions | None = None,
    ) -> RouteSolveResult:
        """Solve a multi-stop route via ``NAServer/Route/solve``."""
        form = build_route_solve_form(stops, options)
        return parse_route_solve(self._json("POST", f"{self.path}/Route/solve", data=form))

    def service_area(
        self,
        facilities: Sequence[RouteStop | tuple[float, float]],
        breaks: Sequence[float],
        options: ServiceAreaOptions | None = None,
    ) -> ServiceAreaResult:
        """Solve service-area isochrone polygons via ``NAServer/ServiceArea/solveServiceArea``."""
        form = build_service_area_form(facilities, breaks, options)
        return parse_service_area(self._json("POST", f"{self.path}/ServiceArea/solveServiceArea", data=form))

    def od_cost_matrix(
        self,
        origins: Sequence[RouteStop | tuple[float, float]],
        destinations: Sequence[RouteStop | tuple[float, float]],
        options: OdCostMatrixOptions | None = None,
    ) -> OdCostMatrixResult:
        """Solve an origin-destination cost matrix via ``NAServer/ODCostMatrix/solveODCostMatrix``."""
        form = build_od_matrix_form(origins, destinations, options)
        return parse_od_cost_matrix(self._json("POST", f"{self.path}/ODCostMatrix/solveODCostMatrix", data=form))

    def closest_facility(
        self,
        incidents: Sequence[RouteStop | tuple[float, float]],
        facilities: Sequence[RouteStop | tuple[float, float]],
        options: ClosestFacilityOptions | None = None,
    ) -> ClosestFacilityResult:
        """Solve closest facilities via ``NAServer/ClosestFacility/solveClosestFacility``."""
        form = build_closest_facility_form(incidents, facilities, options)
        return parse_closest_facility(
            self._json("POST", f"{self.path}/ClosestFacility/solveClosestFacility", data=form)
        )

    def location_allocation(
        self,
        facilities: Sequence[RouteStop | tuple[float, float]],
        demand_points: Sequence[DemandPoint | tuple[float, float]],
        options: LocationAllocationOptions | None = None,
    ) -> LocationAllocationResult:
        """Solve location-allocation via ``NAServer/LocationAllocation/solveLocationAllocation``."""
        form = build_location_allocation_form(facilities, demand_points, options)
        return parse_location_allocation(
            self._json("POST", f"{self.path}/LocationAllocation/solveLocationAllocation", data=form)
        )
# gen_sync: end RoutingClient


class AsyncRoutingClient(_AsyncProtocol):
    """Asynchronous Honua network routing client targeting ``NAServer`` endpoints."""

    def __init__(self, client: SupportsAsyncRequest, service_id: str | ServiceAddress = "Routing") -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = _service_path(service_id, "NAServer", str(client_base_url(client)))

    async def service_info(self) -> RoutingServiceInfo:
        """Describe the NAServer service and its advertised analysis layers."""
        return parse_service_info(await self._json("GET", self.path, params={"f": "json"}))

    async def layer_info(self, layer_name: str) -> JsonObject:
        """Fetch metadata for one NAServer analysis layer (e.g. ``Route``)."""
        segment = _validate_layer_name(layer_name)
        return await self._json("GET", f"{self.path}/{segment}", params={"f": "json"})

    async def solve(
        self,
        stops: Sequence[RouteStop | tuple[float, float]],
        options: RouteSolveOptions | None = None,
    ) -> RouteSolveResult:
        """Solve a multi-stop route via ``NAServer/Route/solve``."""
        form = build_route_solve_form(stops, options)
        return parse_route_solve(await self._json("POST", f"{self.path}/Route/solve", data=form))

    async def service_area(
        self,
        facilities: Sequence[RouteStop | tuple[float, float]],
        breaks: Sequence[float],
        options: ServiceAreaOptions | None = None,
    ) -> ServiceAreaResult:
        """Solve service-area isochrone polygons via ``NAServer/ServiceArea/solveServiceArea``."""
        form = build_service_area_form(facilities, breaks, options)
        return parse_service_area(await self._json("POST", f"{self.path}/ServiceArea/solveServiceArea", data=form))

    async def od_cost_matrix(
        self,
        origins: Sequence[RouteStop | tuple[float, float]],
        destinations: Sequence[RouteStop | tuple[float, float]],
        options: OdCostMatrixOptions | None = None,
    ) -> OdCostMatrixResult:
        """Solve an origin-destination cost matrix via ``NAServer/ODCostMatrix/solveODCostMatrix``."""
        form = build_od_matrix_form(origins, destinations, options)
        return parse_od_cost_matrix(await self._json("POST", f"{self.path}/ODCostMatrix/solveODCostMatrix", data=form))

    async def closest_facility(
        self,
        incidents: Sequence[RouteStop | tuple[float, float]],
        facilities: Sequence[RouteStop | tuple[float, float]],
        options: ClosestFacilityOptions | None = None,
    ) -> ClosestFacilityResult:
        """Solve closest facilities via ``NAServer/ClosestFacility/solveClosestFacility``."""
        form = build_closest_facility_form(incidents, facilities, options)
        return parse_closest_facility(
            await self._json("POST", f"{self.path}/ClosestFacility/solveClosestFacility", data=form)
        )

    async def location_allocation(
        self,
        facilities: Sequence[RouteStop | tuple[float, float]],
        demand_points: Sequence[DemandPoint | tuple[float, float]],
        options: LocationAllocationOptions | None = None,
    ) -> LocationAllocationResult:
        """Solve location-allocation via ``NAServer/LocationAllocation/solveLocationAllocation``."""
        form = build_location_allocation_form(facilities, demand_points, options)
        return parse_location_allocation(
            await self._json("POST", f"{self.path}/LocationAllocation/solveLocationAllocation", data=form)
        )
