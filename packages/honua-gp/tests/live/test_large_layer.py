"""The geoprocessing count and cursors reach every row of a layer that spans many server pages."""

from __future__ import annotations

import os

import httpx
import pytest

import honua_gp
from honua_gp.management import GetCount, MakeFeatureLayer, SelectLayerByAttribute

LAYER_URI = "honua://services/large_layer/0"
FIRST_ID = 12_000_001
LARGE_SELECTION = 1_200


@pytest.fixture(scope="module")
def server_ids() -> set[int]:
    response = httpx.get(
        f"{os.environ['HONUA_BASE_URL'].rstrip('/')}/rest/services/large_layer/FeatureServer/0/query",
        params={"f": "json", "where": "1=1", "returnIdsOnly": "true"},
        headers={"X-API-Key": os.environ.get("HONUA_API_KEY", "")},
        timeout=60.0,
    )
    response.raise_for_status()
    return {int(value) for value in response.json()["objectIds"]}


def test_the_count_and_the_search_cursor_match_the_server(server_ids: set[int]) -> None:
    assert GetCount(LAYER_URI) == len(server_ids) == 50_000
    with honua_gp.da.SearchCursor(LAYER_URI, ["OID@", "note", "SHAPE@"]) as cursor:
        rows = list(cursor)
    assert len(rows) == len(server_ids)
    assert {object_id for object_id, _, _ in rows} == server_ids
    assert sum(note is None for _, note, _ in rows) == len(server_ids) // 5
    assert sum(shape is None for _, _, shape in rows) == len(server_ids) // 20


def test_a_large_selection_is_counted_and_read_completely(server_ids: set[int]) -> None:
    MakeFeatureLayer(LAYER_URI, "parcels", "zone <> 0")
    selection = SelectLayerByAttribute("parcels", "NEW_SELECTION", f"objectid < {FIRST_ID + LARGE_SELECTION}")
    selected = {key for key in server_ids if key < FIRST_ID + LARGE_SELECTION and (key - FIRST_ID + 1) % 7 != 0}
    with honua_gp.da.SearchCursor("parcels", ["OID@"]) as cursor:
        ids = [object_id for (object_id,) in cursor]
    assert (selection.count, GetCount("parcels"), len(ids)) == (len(selected), len(selected), len(selected))
    assert set(ids) == selected


def test_the_update_cursor_visits_every_row(server_ids: set[int]) -> None:
    with honua_gp.da.UpdateCursor(LAYER_URI, ["OID@"]) as cursor:
        ids = [object_id for (object_id,) in cursor]
    assert (len(ids), set(ids)) == (len(server_ids), server_ids)
