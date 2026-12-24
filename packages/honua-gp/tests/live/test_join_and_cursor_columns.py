"""Columns that a spatial join and the cursors read from a real server, checked against its query endpoint."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

import honua_gp
from honua_gp import HonuaGpConfigurationError
from honua_gp.analysis import Near, SpatialJoin
from honua_gp.management import MakeFeatureLayer, SelectLayerByAttribute
from honua_sdk import HonuaClient

POINTS_URI = "honua://services/test_service/0"
ZONES_URI = "honua://services/test_service/1"
PARCELS_URI = "honua://services/large_layer/0"


def _attributes(service: str, where: str) -> list[dict[str, Any]]:
    response = httpx.get(
        f"{os.environ['HONUA_BASE_URL'].rstrip('/')}/rest/services/{service}/FeatureServer/0/query",
        params={"f": "json", "where": where, "outFields": "*", "returnGeometry": "false"},
        headers={"X-API-Key": os.environ.get("HONUA_API_KEY", "")},
        timeout=60.0,
    )
    response.raise_for_status()
    return [feature["attributes"] for feature in response.json()["features"]]


@pytest.fixture
def marker() -> Iterator[str]:
    name = f"gp-live-{uuid.uuid4().hex}"
    yield name
    with honua_gp.da.UpdateCursor(POINTS_URI, ["OID@"], f"name = '{name}'") as cursor:
        for _ in cursor:
            cursor.deleteRow()


def test_a_spatial_join_brings_the_columns_of_the_join_layer() -> None:
    honua_gp.env.overwriteOutput = True
    with honua_gp.da.SearchCursor(ZONES_URI, ["SHAPE@XY", "zone"]) as cursor:
        zone_at = dict(cursor)
    with honua_gp.da.SearchCursor(POINTS_URI, ["OID@", "SHAPE@XY"]) as cursor:
        expected = {object_id: zone_at.get(position) for object_id, position in cursor}
    SpatialJoin(POINTS_URI, ZONES_URI, "joined")
    with honua_gp.da.SearchCursor("joined", ["objectid", "zone"]) as cursor:
        assert dict(cursor) == expected
    assert set(expected.values()) > {None}


def test_a_job_writes_the_values_of_the_target_as_the_layer_does_in_geojson() -> None:
    """The tool relies on this when it reads the target's own value of a field that both layers have."""

    honua_gp.env.overwriteOutput = True
    SpatialJoin(POINTS_URI, ZONES_URI, "joined")
    with HonuaClient(os.environ["HONUA_BASE_URL"], api_key=os.environ["HONUA_API_KEY"]) as client:
        rows = client.feature_server("test_service").query_items(0, extra_params={"f": "geojson"})
        written = {row.raw["properties"]["objectid"]: row.raw["properties"] for row in rows}
    with honua_gp.da.SearchCursor("joined", "*") as cursor:
        joined = [dict(zip(cursor.fields, values, strict=True)) for values in cursor]
    assert {row["objectid"]: {name: row[name] for name in written[row["objectid"]]} for row in joined} == written


def test_near_measures_in_the_coordinate_system_of_the_layer() -> None:
    honua_gp.env.overwriteOutput = True
    MakeFeatureLayer(PARCELS_URI, "first", "objectid = 12000001")
    MakeFeatureLayer(PARCELS_URI, "other", "objectid = 12000003")
    shapes = []
    for name in ("first", "other"):
        with honua_gp.da.SearchCursor(name, ["SHAPE@JSON"]) as cursor:
            shapes += [json.loads(shape) for (shape,) in cursor]
    result = Near("first", "other")
    with honua_gp.da.SearchCursor(result, ["NEAR_DIST"]) as cursor:
        ((distance,),) = list(cursor)
    first, other = ([vertex[0] for vertex in shape["rings"][0]] for shape in shapes)
    assert distance == pytest.approx(min(other) - max(first))


def test_a_star_reads_every_column(marker: str) -> None:
    with honua_gp.da.InsertCursor(POINTS_URI, ["name", "status", "SHAPE@XY"]) as cursor:
        cursor.insertRow([marker, "active", (-122.45, 37.75)])
    with honua_gp.da.SearchCursor(POINTS_URI, "*", f"name = '{marker}'") as cursor:
        (row,) = [dict(zip(cursor.fields, values, strict=True)) for values in cursor]
    (expected,) = _attributes("test_service", f"name = '{marker}'")
    assert expected.items() <= row.items()
    assert (-122.45, 37.75) in row.values()


def test_a_row_without_a_shape_is_editable_and_a_shape_is_not_cleared_silently(marker: str) -> None:
    with honua_gp.da.InsertCursor(POINTS_URI, ["name", "status"]) as cursor:
        cursor.insertRow([marker, "active"])
    MakeFeatureLayer(POINTS_URI, "scratch", f"name = '{marker}'")
    with honua_gp.da.UpdateCursor("scratch", ["status", "SHAPE@"]) as cursor:
        for _status, shape in cursor:
            assert shape is None
            cursor.updateRow(["closed", shape])
    assert [row["status"] for row in _attributes("test_service", f"name = '{marker}'")] == ["closed"]
    with honua_gp.da.UpdateCursor("scratch", ["SHAPE@XY"]) as cursor:
        for _ in cursor:
            cursor.updateRow([(-122.45, 37.75)])
    with honua_gp.da.UpdateCursor("scratch", ["SHAPE@"]) as cursor:
        for _ in cursor:
            with pytest.raises(HonuaGpConfigurationError, match="cannot be set to None"):
                cursor.updateRow([None])


def test_a_shape_put_back_after_a_reset_is_the_one_the_server_keeps(marker: str) -> None:
    original, moved = (-122.45, 37.75), (-122.4, 37.7)
    with honua_gp.da.InsertCursor(POINTS_URI, ["name", "SHAPE@XY"]) as cursor:
        cursor.insertRow([marker, original])
    MakeFeatureLayer(POINTS_URI, "scratch", f"name = '{marker}'")
    with honua_gp.da.UpdateCursor("scratch", ["SHAPE@XY"]) as cursor:
        next(cursor)
        cursor.updateRow([moved])
        cursor.reset()
        assert next(cursor) == [pytest.approx(moved)]
        cursor.updateRow([original])
    with honua_gp.da.SearchCursor("scratch", ["SHAPE@XY"]) as cursor:
        assert list(cursor) == [(pytest.approx(original),)]


def test_a_spatial_join_of_a_selection_gives_only_the_selected_features() -> None:
    honua_gp.env.overwriteOutput = True
    names = {row["objectid"]: row["name"] for row in _attributes("test_service", "1=1")}
    selected = sorted(names)[::2]
    MakeFeatureLayer(POINTS_URI, "some_points")
    SelectLayerByAttribute("some_points", "NEW_SELECTION", f"objectid IN ({', '.join(map(str, selected))})")
    SpatialJoin("some_points", ZONES_URI, "joined")
    with honua_gp.da.SearchCursor("joined", ["objectid", "name"]) as cursor:
        assert dict(cursor) == {object_id: names[object_id] for object_id in selected}
