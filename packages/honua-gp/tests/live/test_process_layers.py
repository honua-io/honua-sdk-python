"""Processes read the layer that a script names when its number in the service is not its stored id."""

from __future__ import annotations

import pytest

import honua_gp
from honua_gp.analysis import Buffer, SpatialJoin
from honua_gp.management import Dissolve

PARCELS_URI = "honua://services/large_layer/0"
FIRST_PARCELS = "objectid IN (12000001, 12000002)"


@pytest.fixture(autouse=True)
def _overwrite_outputs() -> None:
    honua_gp.env.overwriteOutput = True


def _rows(name: str, *fields: str) -> list[tuple[object, ...]]:
    with honua_gp.da.SearchCursor(name, list(fields)) as cursor:
        return sorted(cursor)


def test_a_buffer_reads_the_named_layer() -> None:
    Buffer(PARCELS_URI, "buffered", "10 Meters", where_clause=FIRST_PARCELS)
    assert _rows("buffered", "objectid", "name") == [(12000001, "parcel-1"), (12000002, "parcel-2")]


def test_a_dissolve_reads_the_named_layer() -> None:
    Dissolve(PARCELS_URI, "dissolved", "name", where_clause=FIRST_PARCELS)
    assert _rows("dissolved", "name") == [("parcel-1",), ("parcel-2",)]


def test_a_spatial_join_reads_both_named_layers() -> None:
    honua_gp.management.MakeFeatureLayer(PARCELS_URI, "first_parcels", FIRST_PARCELS)
    SpatialJoin("first_parcels", "honua://services/test_service/1", "joined")
    assert _rows("joined", "objectid", "name", "JOIN_COUNT") == [(12000001, "parcel-1", 0), (12000002, "parcel-2", 0)]
