"""How the flat ring list of a GeoServices polygon becomes parts with holes."""

from __future__ import annotations

import pytest

from honua_sdk._rings import Ring, group_rings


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
