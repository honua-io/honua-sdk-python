"""Tests for RoutingClient / AsyncRoutingClient targeting Honua NAServer endpoints."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError
from honua_sdk.models import ServiceAddress
from honua_sdk.protocols import (
    AsyncRoutingClient,
    HonuaRoutingError,
    OdCostMatrixOptions,
    RouteBarrier,
    RouteSolveOptions,
    RouteStop,
    RoutingClient,
    ServiceAreaOptions,
)
from honua_sdk.protocols._routing_codec import parse_od_cost_matrix

_SERVICE_INFO_BODY = {
    "serviceDescription": "Honua Network Routing",
    "routeLayers": ["Route"],
    "serviceAreaLayers": ["ServiceArea"],
    "closestFacilityLayers": ["ClosestFacility"],
    "odCostMatrixLayers": ["ODCostMatrix"],
    "locationAllocationLayers": [],
}
_ROUTE_SOLVE_BODY = {
    "routes": {
        "geometryType": "esriGeometryPolyline",
        "spatialReference": {"wkid": 4326},
        "features": [
            {
                "attributes": {"Name": "Route 1", "Total_Length": 4250.5, "Total_TravelTime": 8.25},
                "geometry": {
                    "paths": [[[-157.858, 21.307], [-157.84, 21.29], [-157.826, 21.279]]],
                    "spatialReference": {"wkid": 4326},
                },
            }
        ],
    },
    "directions": [
        {
            "routeId": 1,
            "routeName": "Route 1",
            "summary": {"totalLength": 4250.5, "totalTime": 8.25, "totalDriveTime": 8.25},
            "features": [
                {"attributes": {"text": "Start on King St", "length": 1200.0, "time": 2.5, "maneuverType": "esriDMTDepart"}}
            ],
        }
    ],
    "messages": [{"type": 1, "description": "Solved cleanly"}],
}
_SERVICE_AREA_BODY = {
    "saPolygons": {
        "geometryType": "esriGeometryPolygon",
        "spatialReference": {"wkid": 4326},
        "features": [
            {
                "attributes": {"ObjectID": 1, "FacilityID": 1, "Name": "Facility 1 : 0 - 5", "FromBreak": 0.0, "ToBreak": 5.0},
                "geometry": {
                    "rings": [[[-157.86, 21.30], [-157.85, 21.30], [-157.85, 21.31], [-157.86, 21.30]]],
                    "spatialReference": {"wkid": 4326},
                },
            }
        ],
    }
}
_OD_MATRIX_BODY = {
    "odLines": {
        "geometryType": "esriGeometryPolyline",
        "spatialReference": {"wkid": 4326},
        "features": [
            {
                "attributes": {"OriginID": 1, "DestinationID": 1, "DestinationRank": 1, "Total_Time": 7.4, "Total_Distance": 3900.0},
                "geometry": {"paths": [[[-157.858, 21.307], [-157.826, 21.279]]]},
            }
        ],
    }
}
_STATIC_ROUTES: dict[str, dict[str, Any]] = {
    "/rest/services/Routing/NAServer": _SERVICE_INFO_BODY,
    "/rest/services/Routing/NAServer/Route": {"layerName": "Route", "layerType": "esriNAServerRouteLayer"},
    "/rest/services/Routing/NAServer/ServiceArea/solveServiceArea": _SERVICE_AREA_BODY,
    "/rest/services/Routing/NAServer/ODCostMatrix/solveODCostMatrix": _OD_MATRIX_BODY,
}


def _routing_handler(captured: list[tuple[str, str, dict[str, str]]]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8")
        form = {k: v[0] for k, v in parse_qs(body).items()} if body else {}
        captured.append((request.method, request.url.path, form))
        if request.url.path == "/rest/services/Routing/NAServer/Route/solve":
            if form.get("travelMode") == "unsupported":
                return httpx.Response(200, json={"error": {"code": 400, "message": "Unsupported travel mode"}})
            return httpx.Response(200, json=_ROUTE_SOLVE_BODY)
        payload = _STATIC_ROUTES.get(request.url.path)
        return httpx.Response(200, json=payload) if payload is not None else httpx.Response(404)

    return handler


def test_sync_routing_discovery_and_route_solve() -> None:
    captured: list[tuple[str, str, dict[str, str]]] = []
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_routing_handler(captured))) as client:
        routing = client.routing()
        assert isinstance(routing, RoutingClient)
        info = routing.service_info()
        assert info.route_layers == ("Route",) and info.od_cost_matrix_layers == ("ODCostMatrix",)
        assert routing.layer_info("Route")["layerName"] == "Route"

        barriers = (
            RouteBarrier("point", {"x": -157.84, "y": 21.29}),
            RouteBarrier("line", {"paths": [[[-157.85, 21.29], [-157.84, 21.30]]]}),
            RouteBarrier("polygon", {"rings": [[[-157.85, 21.28], [-157.84, 21.28], [-157.84, 21.29], [-157.85, 21.28]]]}),
        )
        res = routing.solve(
            [RouteStop(-157.858, 21.307, name="Start"), (-157.826, 21.279)],
            RouteSolveOptions(
                travel_mode="driving", barriers=barriers, return_routes=True,
                return_directions=True, in_sr=4326, out_sr=4326, extra_params={"findBestSequence": "false"},
            ),
        )
        assert res.total_length_meters == 4250.5 and res.total_travel_time_minutes == 8.25
        assert res.routes[0].name == "Route 1" and res.directions[0].steps[0].text == "Start on King St"
        assert res.messages[0].description == "Solved cleanly"
        solve_form = captured[2][2]
        assert solve_form["travelMode"] == "driving" and solve_form["returnDirections"] == "true"
        assert {"barriers", "polylineBarriers", "polygonBarriers"} <= set(solve_form)
        assert json.loads(solve_form["stops"])["features"][0]["attributes"]["Name"] == "Start"
        with pytest.raises(HonuaHttpError, match="Unsupported travel mode"):
            routing.solve([(-157.858, 21.307), (-157.826, 21.279)], RouteSolveOptions(travel_mode="unsupported"))


def test_sync_routing_service_area_and_od_matrix() -> None:
    captured: list[tuple[str, str, dict[str, str]]] = []
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_routing_handler(captured))) as client:
        routing = client.routing()
        sa = routing.service_area(
            [(-157.858, 21.307)], [5.0, 10.0], ServiceAreaOptions(travel_direction="to_facility", travel_mode={"name": "Walking"})
        )
        assert len(sa.polygons) == 1 and sa.polygons[0].to_break == 5.0
        assert captured[0][2]["defaultBreaks"] == "5.0,10.0"
        assert captured[0][2]["travelDirection"] == "esriNATravelDirectionToFacility"
        assert json.loads(captured[0][2]["travelMode"]) == {"name": "Walking"}

        od = routing.od_cost_matrix(
            [(-157.858, 21.307)],
            [(-157.826, 21.279)],
            OdCostMatrixOptions(cutoff=15.0, target_destination_count=2, output_type="straight_lines"),
        )
        assert len(od.entries) == 1 and od.entries[0].total_time_minutes == 7.4
        assert od.entries[0].paths == (((-157.858, 21.307), (-157.826, 21.279)),)
        assert captured[1][2]["outputType"] == "esriNAODOutputStraightLines"
        assert captured[1][2]["defaultCutoff"] == "15.0" and captured[1][2]["defaultTargetDestinationCount"] == "2"


@pytest.mark.anyio
async def test_async_routing_parity() -> None:
    captured: list[tuple[str, str, dict[str, str]]] = []
    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_routing_handler(captured))) as client:
        routing = client.routing(ServiceAddress("https://demo.honua.io/rest/services/Routing/NAServer"))
        assert isinstance(routing, AsyncRoutingClient)
        assert (await routing.service_info()).service_area_layers == ("ServiceArea",)
        assert (await routing.layer_info("Route"))["layerName"] == "Route"
        assert (await routing.solve([(-157.858, 21.307), (-157.826, 21.279)])).total_length_meters == 4250.5
        assert len((await routing.service_area([(-157.858, 21.307)], [5.0])).polygons) == 1
        assert len((await routing.od_cost_matrix([(-157.858, 21.307)], [(-157.826, 21.279)])).entries) == 1


def test_routing_validation_errors() -> None:
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda _: httpx.Response(200, json={}))) as client:
        routing = client.routing()
        with pytest.raises(HonuaRoutingError, match="layer_name"):
            routing.layer_info("   ")
        with pytest.raises(HonuaRoutingError, match="At least two stops"):
            routing.solve([(-157.858, 21.307)])
        with pytest.raises(HonuaRoutingError, match="finite"):
            routing.solve([(-157.858, float("nan")), (-157.826, 21.279)])
        with pytest.raises(HonuaRoutingError, match="RouteStop"):
            routing.solve(["bad-stop", (-157.826, 21.279)])  # type: ignore[list-item]
        with pytest.raises(HonuaRoutingError, match="positive integer WKID"):
            routing.solve([(-157.858, 21.307), (-157.826, 21.279)], RouteSolveOptions(out_sr=0))
        with pytest.raises(HonuaRoutingError, match="travel_mode"):
            routing.solve([(-157.858, 21.307), (-157.826, 21.279)], RouteSolveOptions(travel_mode="  "))
        with pytest.raises(HonuaRoutingError, match="barrier kind"):
            routing.solve([(-157.858, 21.307), (-157.826, 21.279)], RouteSolveOptions(barriers=[RouteBarrier("bad", {})]))  # type: ignore[arg-type]
        with pytest.raises(HonuaRoutingError, match="facility"):
            routing.service_area([], [5.0])
        with pytest.raises(HonuaRoutingError, match="breaks"):
            routing.service_area([(-157.858, 21.307)], [-5.0])
        with pytest.raises(HonuaRoutingError, match="travel_direction"):
            routing.service_area([(-157.858, 21.307)], [5.0], ServiceAreaOptions(travel_direction="sideways"))  # type: ignore[arg-type]
        with pytest.raises(HonuaRoutingError, match="origin and one destination"):
            routing.od_cost_matrix([], [(-157.826, 21.279)])
        with pytest.raises(HonuaRoutingError, match="output_type"):
            routing.od_cost_matrix([(-157.858, 21.307)], [(-157.826, 21.279)], OdCostMatrixOptions(output_type="true_shape"))  # type: ignore[arg-type]
        with pytest.raises(HonuaRoutingError, match="cutoff"):
            routing.od_cost_matrix([(-157.858, 21.307)], [(-157.826, 21.279)], OdCostMatrixOptions(cutoff=0.0))
        with pytest.raises(HonuaRoutingError, match="target_destination_count"):
            routing.od_cost_matrix([(-157.858, 21.307)], [(-157.826, 21.279)], OdCostMatrixOptions(target_destination_count=0))


@pytest.mark.parametrize("missing", [{}, None])
def test_a_cost_the_server_does_not_give_is_not_zero(missing: dict[str, Any] | None) -> None:
    def feature(**given: Any) -> dict[str, Any]:
        names = ("Total_Length", "Total_TravelTime", "Total_Time", "Total_Distance", "FromBreak", "ToBreak")
        nulls = dict.fromkeys((*names, "DestinationRank", "FacilityRank")) if missing is None else {}
        return {"features": [{"attributes": {**nulls, **given}}]}

    answers: dict[str, Any] = {
        "solve": {"routes": feature(), "directions": [{"summary": {}, "features": [{"attributes": {"text": "go"}}]}]},
        "solveServiceArea": {"saPolygons": feature()},
        "solveODCostMatrix": {"odLines": feature()},
        "solveClosestFacility": {"routes": feature()},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=answers[request.url.path.rsplit("/", 1)[-1]])

    here, there = [(-157.858, 21.307)], [(-157.826, 21.279)]
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        routing = client.routing()
        solved = routing.solve([*here, *there])
        area = routing.service_area(here, [5.0]).polygons[0]
        entry = routing.od_cost_matrix(here, there).entries[0]
        facility = routing.closest_facility(here, there).routes[0]
    guide = solved.directions[0]
    costs = (
        solved.total_length_meters, solved.total_travel_time_minutes, guide.total_length_meters,
        guide.total_time_minutes, guide.total_drive_time_minutes, guide.steps[0].length_meters,
        guide.steps[0].time_minutes, area.from_break, area.to_break, entry.total_time_minutes,
        entry.total_distance_meters, entry.destination_rank, facility.total_length_meters,
        facility.total_travel_time_minutes, facility.facility_rank,
    )
    assert set(costs) == {None}


def test_a_cost_of_zero_stays_zero() -> None:
    attributes = {"DestinationRank": 1, "Total_Time": 0, "Total_Distance": 0.0}
    entry = parse_od_cost_matrix({"odLines": {"features": [{"attributes": attributes}]}}).entries[0]
    assert (entry.total_time_minutes, entry.total_distance_meters, entry.destination_rank) == (0.0, 0.0, 1)
