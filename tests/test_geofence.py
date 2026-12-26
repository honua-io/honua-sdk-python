"""Tests for honua_sdk.geofence (GeoJSON-to-WKT, rule specs, and GeofenceMonitor)."""

from __future__ import annotations

import pytest

from honua_sdk.geofence import (
    GeofenceMonitor,
    GeofenceRuleSpec,
    GeofenceZoneSpec,
    geometry_to_wkt,
)

SQUARE = {
    "type": "Polygon",
    "coordinates": [[[0, 0], [10, 0], [10, 10], [0, 10]]],  # deliberately unclosed
}

SQUARE_WITH_HOLE = {
    "type": "Polygon",
    "coordinates": [
        [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]],
        [[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]],
    ],
}

MULTI = {
    "type": "MultiPolygon",
    "coordinates": [
        [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]],
        [[[10, 10], [12, 10], [12, 12], [10, 12], [10, 10]]],
    ],
}


class _GeoObj:
    def __init__(self, geo: dict[str, object]) -> None:
        self.__geo_interface__ = geo


def test_geometry_to_wkt_polygon_feature_geo_interface_and_multipolygon() -> None:
    assert geometry_to_wkt(SQUARE) == "POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0))"
    assert geometry_to_wkt({"type": "Feature", "geometry": SQUARE, "properties": {}}) == (
        "POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0))"
    )
    assert geometry_to_wkt(_GeoObj(SQUARE_WITH_HOLE)).startswith("POLYGON ((0 0, 10 0")
    assert geometry_to_wkt(MULTI).startswith("MULTIPOLYGON (((0 0,")
    maui_poly = {
        "type": "Polygon",
        "coordinates": [[
            [-156.345678, 20.812345],
            [-156.341234, 20.812345],
            [-156.341234, 20.819876],
            [-156.345678, 20.819876],
        ]],
    }
    assert geometry_to_wkt(maui_poly) == (
        "POLYGON ((-156.345678 20.812345, -156.341234 20.812345, "
        "-156.341234 20.819876, -156.345678 20.819876, -156.345678 20.812345))"
    )

    with pytest.raises(ValueError, match="Polygon or MultiPolygon"):
        geometry_to_wkt({"type": "Point", "coordinates": [1, 2]})
    with pytest.raises(ValueError, match="at least 3"):
        geometry_to_wkt({"type": "Polygon", "coordinates": [[[0, 0], [1, 1]]]})
    with pytest.raises(TypeError, match="__geo_interface__"):
        geometry_to_wkt("not-a-geometry")


def test_zone_and_rule_specs_emit_server_payloads() -> None:
    zone = GeofenceZoneSpec.from_geometry("fleet", "yard", SQUARE, metadata={"site": "main"})
    assert zone.to_request_dict() == {
        "serviceId": "fleet",
        "zoneName": "yard",
        "wkt": "POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0))",
        "srid": 4326,
        "metadata": {"site": "main"},
        "isActive": True,
    }

    enter = GeofenceRuleSpec.enter(("fleet", 0, "entered-yard"), zone_id=7, severity="info", channels=("webhook",))
    exit_rule = GeofenceRuleSpec.exit(("fleet", 0, "left-yard"), zone_id=7)
    dwell = GeofenceRuleSpec.dwell(("fleet", 0, "loitering"), 120.0, zone_id=7)
    assert enter.to_request_dict()["triggerType"] == "geofence_enter"
    assert enter.to_request_dict()["channels"] == ["webhook"]
    assert exit_rule.to_request_dict()["triggerType"] == "geofence_exit"
    assert dwell.to_request_dict()["conditionsJson"] == '{"dwellSeconds":120.0}'

    with pytest.raises(ValueError, match="positive finite"):
        GeofenceRuleSpec.dwell(("fleet", 0, "bad"), 0)
    with pytest.raises(TypeError, match="unexpected keyword argument 'bogus'"):
        GeofenceRuleSpec.enter(("fleet", 0, "bad"), bogus=True)


def test_geofence_monitor_enter_dwell_exit_and_hole_exclusion() -> None:
    monitor = GeofenceMonitor({"yard": SQUARE_WITH_HOLE}, dwell_seconds=10.0)
    assert monitor.zone_ids() == ("yard",)

    assert monitor.update("v1", (-1, 5), timestamp=0.0) == []
    assert monitor.update("v1", (5, 5), timestamp=1.0) == []  # inside hole!
    entered = monitor.update("v1", (2, 2), timestamp=5.0)
    assert [(e.entity_id, e.zone_id, e.kind) for e in entered] == [("v1", "yard", "enter")]

    assert monitor.update("v1", (2, 2), timestamp=14.0) == []
    dwelled = monitor.update("v1", (2, 2), timestamp=15.0)
    assert [(e.entity_id, e.zone_id, e.kind) for e in dwelled] == [("v1", "yard", "dwell")]
    assert monitor.update("v1", (2, 2), timestamp=25.0) == []  # dwell emitted once

    exited = monitor.update("v1", (5, 5), timestamp=30.0)  # moving into hole exits
    assert [(e.entity_id, e.zone_id, e.kind) for e in exited] == [("v1", "yard", "exit")]


@pytest.mark.anyio
async def test_geofence_monitor_hysteresis_and_async_update() -> None:
    monitor = GeofenceMonitor({"z1": MULTI}, hysteresis_count=2)
    assert await monitor.aupdate("truck", (1, 1), timestamp=0.0) == []
    entered = await monitor.aupdate("truck", (1, 1), timestamp=1.0)
    assert [e.kind for e in entered] == ["enter"]
    assert await monitor.aupdate("truck", (50, 50), timestamp=2.0) == []  # single glitch suppressed
    exited = await monitor.aupdate("truck", (11, 11), timestamp=3.0)  # second island keeps inside
    assert exited == []
    assert await monitor.aupdate("truck", (50, 50), timestamp=4.0) == []
    exited = await monitor.aupdate("truck", (50, 50), timestamp=5.0)
    assert [e.kind for e in exited] == ["exit"]

    monitor.remove_zone("z1")
    assert monitor.zone_ids() == ()
