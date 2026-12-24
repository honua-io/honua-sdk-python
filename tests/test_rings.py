"""How the flat ring list of a GeoServices polygon becomes parts with holes."""

from __future__ import annotations

import math
import time

import pytest

from honua_sdk._rings import Ring, group_rings, signed_area
from honua_sdk.models._geometry import geometry_to_shapely


def _square(left: float, size: float) -> Ring:
    """A closed square on the x axis, clockwise like an exterior."""
    right = left + size
    return [[left, 0.0], [left, size], [right, size], [right, 0.0], [left, 0.0]]


def _hole(left: float, bottom: float, size: float) -> Ring:
    right, top = left + size, bottom + size
    return [[left, bottom], [right, bottom], [right, top], [left, top], [left, bottom]]


FIRST, SECOND = _square(0, 10), _square(20, 10)
HOLE_IN_FIRST, HOLE_IN_SECOND = _hole(2, 2, 2), _hole(22, 2, 2)
OUTER, ISLAND, HOLE_IN_ISLAND = _square(0, 100), _square(0, 10), _hole(1, 1, 2)
OUTSIDE = _hole(50, 2, 2)
TOUCHING = _hole(0, 0, 4)


@pytest.mark.parametrize(
    ("rings", "parts"),
    [
        ([FIRST, HOLE_IN_FIRST], [[FIRST, HOLE_IN_FIRST]]),
        ([FIRST, SECOND, HOLE_IN_FIRST], [[FIRST, HOLE_IN_FIRST], [SECOND]]),
        ([FIRST, HOLE_IN_SECOND, SECOND], [[FIRST], [SECOND, HOLE_IN_SECOND]]),
        ([OUTER, ISLAND, HOLE_IN_ISLAND], [[OUTER], [ISLAND, HOLE_IN_ISLAND]]),
        ([ISLAND, OUTER, HOLE_IN_ISLAND], [[ISLAND, HOLE_IN_ISLAND], [OUTER]]),
        ([FIRST, SECOND, TOUCHING], [[FIRST, TOUCHING], [SECOND]]),
        ([FIRST, OUTSIDE], [[FIRST], [OUTSIDE]]),
        ([HOLE_IN_FIRST], [[HOLE_IN_FIRST]]),
        ([HOLE_IN_FIRST, FIRST], [[FIRST, HOLE_IN_FIRST]]),
        ([], []),
    ],
    ids=[
        "in-order", "after-both-parts", "before-its-part", "island", "island-first", "touching", "in-no-part", "reversed",
        "hole-first", "no-rings",
    ],
)
def test_a_hole_belongs_to_the_smallest_part_around_it(rings: list[Ring], parts: list[list[Ring]]) -> None:
    assert group_rings(rings) == parts


def _lerp(start: list[float], end: list[float], share: float) -> list[float]:
    return [start[axis] + share * (end[axis] - start[axis]) for axis in (0, 1)]


def test_a_hole_that_touches_a_sloping_edge_stays_a_hole() -> None:
    for step in range(1, 200):
        corners = [[-122.4 + step / 997, 37.7], [-122.1, 37.9 + step / 991], [-121.8 - step / 983, 37.71]]
        middle = [sum(corner[axis] for corner in corners) / 3 for axis in (0, 1)]
        first, second = _lerp(corners[0], corners[1], 0.31), _lerp(corners[0], corners[1], 0.62)
        exterior, hole = [*corners, corners[0]], [first, second, middle, first]
        exterior = exterior if signed_area(exterior) < 0 else exterior[::-1]
        hole = hole if signed_area(hole) > 0 else hole[::-1]
        assert group_rings([exterior, hole]) == [[exterior, hole]]


def test_a_polygon_with_many_rings_is_grouped_quickly() -> None:
    angles = [2 * math.pi * step / 50_000 for step in range(50_000)]
    coast = [[-50 * math.cos(angle), 50 * math.sin(angle)] for angle in angles]
    lakes = [_hole(column - 25, row - 20, 0.5) for row in range(40) for column in range(50)]
    blocks = [_square(200 + 2 * number, 1) for number in range(2_000)]
    yards = [_hole(200.2 + 2 * number, 0.2, 0.5) for number in range(2_000)]
    start = time.process_time()
    parts = group_rings([coast, *lakes, *blocks, *yards])
    assert time.process_time() - start < 5
    assert parts == [[coast, *lakes], *([block, yard] for block, yard in zip(blocks, yards, strict=True))]


def test_an_island_that_fills_a_hole_does_not_own_it() -> None:
    lake = _hole(20, 20, 10)
    island = [lake[2], lake[1], lake[0], lake[3], lake[2]]
    assert group_rings([OUTER, island, lake]) == [[OUTER, lake], [island]]


@pytest.mark.parametrize("start", range(4))
@pytest.mark.parametrize("has_yard", [True, False])
def test_an_island_that_fills_a_hole_may_start_at_another_vertex(start: int, *, has_yard: bool) -> None:
    land = [[-157.82, 21.28], [-157.82, 21.32], [-157.78, 21.32], [-157.78, 21.28], [-157.82, 21.28]]
    corners = [[-157.7925969, 21.3], [-157.8, 21.3093662], [-157.8084863, 21.3], [-157.8, 21.2922348]]
    lake = [*corners, corners[0]]
    turned = [*corners[start:], *corners[:start]][::-1]
    island = [*turned, turned[0]]
    yard = [[[-157.801, 21.299], [-157.799, 21.299], [-157.799, 21.301], [-157.801, 21.299]]] if has_yard else []

    assert group_rings([land, lake, island, *yard]) == [[land, lake], [island, *yard]]


def test_every_shapely_conversion_keeps_a_hole_in_its_part() -> None:
    pytest.importorskip("shapely")
    shape = geometry_to_shapely({"rings": [FIRST, SECOND, HOLE_IN_FIRST]})
    assert shape.is_valid and shape.area == 196


def test_a_geodataframe_keeps_a_hole_in_its_part() -> None:
    pytest.importorskip("geopandas")
    from honua_sdk.geopandas import features_to_geodataframe

    frame = features_to_geodataframe(
        {"features": [{"attributes": {"objectid": 1}, "geometry": {"rings": [FIRST, SECOND, HOLE_IN_FIRST]}}]}
    )
    shape = frame.geometry.iloc[0]
    assert shape.is_valid and shape.area == 196
    assert [len(part.interiors) for part in shape.geoms] == [1, 0]


def test_a_geoprocessing_input_keeps_a_hole_in_its_part() -> None:
    from honua_gp._geojson import geometry_to_geojson

    parts = [[FIRST, HOLE_IN_FIRST], [SECOND]]
    assert geometry_to_geojson({"rings": [FIRST, SECOND, HOLE_IN_FIRST]}) == {
        "type": "MultiPolygon",
        "coordinates": parts,
    }
