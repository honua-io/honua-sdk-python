"""Tests for NAServer Closest Facility routing (sync and async)."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols.routing import (
    AsyncRoutingClient,
    ClosestFacilityOptions,
    ClosestFacilityResult,
    ClosestFacilityRoute,
    HonuaRoutingError,
    RouteBarrier,
    RouteStop,
    RoutingClient,
)

_CLOSEST_FACILITY_BODY: dict[str, Any] = {
    "routes": {
        "geometryType": "esriGeometryPolyline",
        "spatialReference": {"wkid": 4326, "latestWkid": 4326},
        "features": [
            {
                "attributes": {
                    "Name": "Incident 1 - Facility 2",
                    "IncidentID": 1,
                    "FacilityID": 2,
                    "FacilityRank": 1,
                    "Total_Length": 1850.25,
                    "Total_TravelTime": 4.5,
                },
                "geometry": {
                    "paths": [[[-157.858, 21.307], [-157.849, 21.301]]],
                    "spatialReference": {"wkid": 4326},
                },
            },
            {
                "attributes": {
                    "Name": "Incident 1 - Facility 1",
                    "IncidentID": 1,
                    "FacilityID": 1,
                    "FacilityRank": 2,
                    "Total_Length": 3200.0,
                    "Total_TravelTime": 7.2,
                },
                "geometry": {
                    "paths": [[[-157.858, 21.307], [-157.830, 21.290]]],
                },
            },
            "malformed-feature",
        ],
    },
    "directions": [
        {
            "routeId": 1,
            "routeName": "Incident 1 - Facility 2",
            "summary": {"totalLength": 1850.25, "totalTime": 4.5, "totalDriveTime": 4.5},
            "features": [
                {
                    "attributes": {
                        "text": "Head east on Beretania St",
                        "length": 1850.25,
                        "time": 4.5,
                        "maneuverType": "esriDMTDepart",
                    }
                }
            ],
        }
    ],
    "messages": [{"type": 1, "description": "Solved cleanly"}],
}


def _decode_form(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def test_closest_facility_sync_defaults() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"method": request.method, "path": request.url.path, "form": _decode_form(request)})
        return httpx.Response(200, json=_CLOSEST_FACILITY_BODY)

    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        routing = RoutingClient(client, service_id="Honolulu")
        default_res = routing.closest_facility([(-157.858, 21.307)], [RouteStop(-157.83, 21.29, "Station A")])

    assert seen[0]["method"] == "POST"
    assert seen[0]["path"] == "/rest/services/Honolulu/NAServer/ClosestFacility/solveClosestFacility"
    form = seen[0]["form"]
    assert (form["f"], form["defaultTargetFacilityCount"], form["travelDirection"]) == (
        "json",
        "1",
        "esriNATravelDirectionToFacility",
    )
    assert (form["returnDirections"], form["outSR"]) == ("false", "4326")
    assert "defaultCutoff" not in form
    assert isinstance(default_res, ClosestFacilityResult)


def test_closest_facility_sync_options_and_response() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_decode_form(request))
        return httpx.Response(200, json=_CLOSEST_FACILITY_BODY)

    opts = ClosestFacilityOptions(
        target_facility_count=2,
        cutoff=15.0,
        travel_direction="from_facility",
        return_directions=True,
        travel_mode="Driving Time",
        barriers=(RouteBarrier("point", {"x": -157.85, "y": 21.30}),),
        in_sr=4326,
        out_sr=3857,
        extra_params={"impedanceAttributeName": "TravelTime"},
    )
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        routing = RoutingClient(client, service_id="Honolulu")
        opt_res = routing.closest_facility(
            [RouteStop(-157.858, 21.307, "Call 1")],
            [RouteStop(-157.83, 21.29, "Station A"), RouteStop(-157.849, 21.301, "Station B")],
            opts,
        )

    opt_form = seen[0]
    assert (opt_form["defaultTargetFacilityCount"], opt_form["defaultCutoff"], opt_form["travelDirection"]) == (
        "2",
        "15.0",
        "esriNATravelDirectionFromFacility",
    )
    assert (opt_form["returnDirections"], opt_form["travelMode"], opt_form["inSR"], opt_form["outSR"]) == (
        "true",
        "Driving Time",
        "4326",
        "3857",
    )
    assert opt_form["impedanceAttributeName"] == "TravelTime"
    assert (
        len(json.loads(opt_form["incidents"])["features"]),
        len(json.loads(opt_form["facilities"])["features"]),
        len(json.loads(opt_form["barriers"])["features"]),
    ) == (1, 2, 1)
    first, second = opt_res.routes
    assert isinstance(first, ClosestFacilityRoute)
    assert (first.name, first.incident_id, first.facility_id, first.facility_rank) == ("Incident 1 - Facility 2", 1, 2, 1)
    assert first.total_length_meters == pytest.approx(1850.25)
    assert first.total_travel_time_minutes == pytest.approx(4.5)
    assert first.paths == (((-157.858, 21.307), (-157.849, 21.301)),)
    assert first.spatial_reference == {"wkid": 4326}
    assert second.spatial_reference == {"wkid": 4326, "latestWkid": 4326}
    assert opt_res.directions[0].steps[0].text == "Head east on Beretania St"
    assert opt_res.messages[0].description == "Solved cleanly"


def test_closest_facility_async_and_empty_result() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "routes": {"geometryType": "esriGeometryPolyline", "features": []},
                "directions": [],
                "messages": [{"type": 50, "description": "No closest facility could be solved."}],
            },
        )

    async def _run() -> None:
        transport = httpx.MockTransport(handler)
        async with AsyncHonuaClient("https://example.test", transport=transport) as client:
            routing = AsyncRoutingClient(client)
            result = await routing.closest_facility([(-157.858, 21.307)], [(-157.83, 21.29)])

        assert result.routes == ()
        assert result.directions == ()
        assert len(result.messages) == 1
        assert result.messages[0].message_type == 50

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("incidents", "facilities", "options"),
    [
        ([], [(-157.83, 21.29)], None),
        ([(-157.858, 21.307)], [], None),
        ([(-157.858, 21.307)], [(-157.83, 21.29)], ClosestFacilityOptions(target_facility_count=0)),
        ([(-157.858, 21.307)], [(-157.83, 21.29)], ClosestFacilityOptions(target_facility_count=True)),
        ([(-157.858, 21.307)], [(-157.83, 21.29)], ClosestFacilityOptions(cutoff=0.0)),
        ([(-157.858, 21.307)], [(-157.83, 21.29)], ClosestFacilityOptions(cutoff=float("inf"))),
        ([(-157.858, 21.307)], [(-157.83, 21.29)], ClosestFacilityOptions(cutoff=True)),
        (
            [(-157.858, 21.307)],
            [(-157.83, 21.29)],
            ClosestFacilityOptions(travel_direction="sideways"),  # type: ignore[arg-type]
        ),
    ],
)
def test_closest_facility_validation_errors(
    incidents: list[tuple[float, float]],
    facilities: list[tuple[float, float]],
    options: ClosestFacilityOptions | None,
) -> None:
    def unexpected(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("network should not be called for invalid inputs")

    with HonuaClient("https://example.test", transport=httpx.MockTransport(unexpected)) as client:
        routing = RoutingClient(client)
        with pytest.raises(HonuaRoutingError):
            routing.closest_facility(incidents, facilities, options)
