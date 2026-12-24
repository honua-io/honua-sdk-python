"""Spatial filters over gRPC cover the same area as over HTTP, and holes stay in their polygon."""

from __future__ import annotations

import itertools
from typing import Any

import pytest
from honua_sdk._polygon_rings import polygon_parts
from honua_sdk._source_grpc import _build_grpc_request
from honua_sdk.grpc._proto_adapter import _convert_geometry, to_proto_request
from honua_sdk.grpc._models import QueryFeaturesRequest, SpatialFilter, SpatialReference
from honua_sdk.models import Query, SourceDescriptor
from honua_sdk.models._geometry import geometry_to_geo_interface

shapely = pytest.importorskip("shapely")
shape = pytest.importorskip("shapely.geometry").shape

from honua_sdk.geopandas import _geoservices_geometry_to_shapely

_WEB_MERCATOR_EDGE = 20037508.342789244


def _square(west: float, south: float, size: float) -> list[list[float]]:
    """A clockwise ring."""
    return [[west, south], [west, south + size], [west + size, south + size], [west + size, south], [west, south]]


_LEFT, _RIGHT = _square(0, 0, 10), _square(20, 0, 10)
_HOLE_IN_LEFT = _square(2, 2, 2)[::-1]
_HOLE_IN_RIGHT = _square(22, 2, 2)[::-1]


def _sent_area(**query: Any) -> Any:
    """The area that a server reads from the request: the first ring of each polygon less its other rings."""
    descriptor = SourceDescriptor(id="parcels", protocol="grpc")
    geometry = to_proto_request(_build_grpc_request(descriptor, Query(**query), limit=1)).spatial_filter.geometry
    which = geometry.WhichOneof("shape")
    polygons = [geometry.polygon] if which == "polygon" else geometry.multi_polygon.polygons
    rings = [[[(vertex.x, vertex.y) for vertex in ring.coords] for ring in polygon.rings] for polygon in polygons]
    return which, shape({"type": "MultiPolygon", "coordinates": rings})


def test_a_box_across_the_antimeridian_is_sent_as_the_box_on_each_side() -> None:
    which, area = _sent_area(bbox=(170, -20, -170, 10))

    assert which == "multi_polygon"
    assert area.equals(shapely.union(shapely.box(170, -20, 180, 10), shapely.box(-180, -20, -170, 10)))


def test_the_latest_wkid_of_a_filter_says_where_its_box_crosses_the_antimeridian() -> None:
    envelope = {"xmin": 19_000_000, "ymin": 0, "xmax": -19_000_000, "ymax": 10}
    spatial_filter = SpatialFilter(geometry=envelope, spatial_reference=SpatialReference(latest_wkid=3857))

    message = to_proto_request(QueryFeaturesRequest(service_id="s", layer_id=0, spatial_filter=spatial_filter))

    polygons = message.spatial_filter.geometry.multi_polygon.polygons
    assert [max(vertex.x for vertex in polygon.rings[0].coords) for polygon in polygons] == [_WEB_MERCATOR_EDGE, -19_000_000]


def test_a_plain_box_is_sent_as_one_clockwise_ring() -> None:
    which, area = _sent_area(bbox=(0, 0, 10, 10))

    assert which == "polygon"
    assert area.equals(shapely.box(0, 0, 10, 10))
    assert not area.geoms[0].exterior.is_ccw


@pytest.mark.parametrize(
    ("envelope", "wkid", "edge"),
    [((170, 0, -170, 10), 4326, 180), ((19_000_000, 0, -19_000_000, 10), 3857, _WEB_MERCATOR_EDGE)],
)
def test_an_envelope_filter_across_the_antimeridian_covers_both_sides(
    envelope: tuple[float, ...], wkid: int, edge: float
) -> None:
    west, south, east, north = envelope
    geometry = {"xmin": west, "ymin": south, "xmax": east, "ymax": north, "spatialReference": {"wkid": wkid}}

    _, area = _sent_area(spatial_filter={"geometry": geometry})

    assert area.equals(shapely.union(shapely.box(west, south, edge, north), shapely.box(-edge, south, east, north)))


def test_an_envelope_with_swapped_sides_that_is_not_at_the_antimeridian_is_refused() -> None:
    geometry = {"xmin": 500_000, "ymin": 0, "xmax": 400_000, "ymax": 10, "spatialReference": {"wkid": 26910}}

    with pytest.raises(ValueError, match="exceeds xmax"):
        _sent_area(spatial_filter={"geometry": geometry})


@pytest.mark.parametrize(
    "rings",
    [
        [_LEFT, _RIGHT, _HOLE_IN_LEFT, _HOLE_IN_RIGHT],
        [_HOLE_IN_RIGHT, _RIGHT, _HOLE_IN_LEFT, _LEFT],
        [_LEFT, _HOLE_IN_LEFT, _RIGHT, _HOLE_IN_RIGHT],
    ],
)
def test_the_parts_of_a_polygon_filter_keep_their_own_holes(rings: list[Any]) -> None:
    expected = shapely.MultiPolygon([(_LEFT, [_HOLE_IN_LEFT]), (_RIGHT, [_HOLE_IN_RIGHT])])

    which, area = _sent_area(spatial_filter={"geometry": {"rings": rings}})

    assert which == "multi_polygon"
    assert area.is_valid
    assert area.equals(expected)
    assert shape(geometry_to_geo_interface({"rings": rings})).equals(expected)
    assert _geoservices_geometry_to_shapely({"rings": rings}).equals(expected)


@pytest.mark.parametrize("exterior_step", [1, -1])
@pytest.mark.parametrize("hole_step", [1, -1])
def test_a_hole_is_a_hole_whatever_the_direction_of_the_rings(exterior_step: int, hole_step: int) -> None:
    rings = [_LEFT[::exterior_step], _HOLE_IN_LEFT[::hole_step], _RIGHT[::exterior_step], []]
    expected = shapely.MultiPolygon([(_LEFT, [_HOLE_IN_LEFT]), (_RIGHT, [])])

    _, area = _sent_area(spatial_filter={"geometry": {"rings": rings}})

    assert area.is_valid
    assert area.equals(expected)
    assert shape(geometry_to_geo_interface({"rings": rings})).equals(expected)


def _from_each_vertex(ring: list[Any]) -> list[list[Any]]:
    corners = ring[:-1]
    return [[*corners[start:], *corners[:start], corners[start]] for start in range(len(corners))]


@pytest.mark.parametrize("hole", _from_each_vertex([[0.24, 6], [5, 5.5], [5, 6.5], [0.24, 6]]))
def test_a_hole_that_touches_a_slanted_edge_stays_a_hole(hole: list[Any]) -> None:
    exterior = [[0, 0], [0.4, 10], [10, 10], [10, 0], [0, 0]]

    assert polygon_parts([exterior, hole]) == [[exterior, hole]]
    assert polygon_parts([hole[::-1], exterior]) == [[exterior, hole[::-1]]]


@pytest.mark.parametrize("island", _from_each_vertex([[2.3333333, 5], [5, 8], [7.6666667, 5], [5, 7], [2.3333333, 5]]))
def test_a_part_that_touches_the_edge_of_a_notch_stays_a_part(island: list[Any]) -> None:
    notched = [[0, 0], [1, 9], [4, 0.9999999], [6, 0.9999999], [9, 9], [10, 0], [0, 0]]

    assert polygon_parts([notched, island]) == [[notched], [island]]


_OVERLAPPING = {
    "crossing": (shapely.box(0, 0, 10, 10), shapely.box(4, 2, 12, 8)),
    "sharing two lines": (shapely.box(0, 0, 10, 10), shapely.box(5, 0, 14, 10)),
    "sharing a corner": (shapely.box(0, 0, 10, 10), shapely.box(4, 4, 11, 10)),
    "all vertices outside": (shapely.box(0, 0, 10, 10), shapely.box(-2, 4, 12, 6)),
    "all vertices inside": (shapely.box(0, 0, 20, 10) - shapely.box(8, 2, 9, 10), shapely.box(2, 4, 18, 6)),
    "circles": (shapely.Point(0, 0).buffer(1), shapely.Point(0.8, 0).buffer(0.95)),
}


@pytest.mark.parametrize("parts", _OVERLAPPING.values(), ids=_OVERLAPPING)
@pytest.mark.parametrize("step", [1, -1])
def test_parts_that_overlap_stay_two_parts(parts: tuple[Any, Any], step: int) -> None:
    rings = [[list(vertex) for vertex in part.normalize().exterior.coords][::step] for part in parts]

    which, area = _sent_area(spatial_filter={"geometry": shapely.MultiPolygon(parts)})

    assert polygon_parts(rings) == [[rings[0]], [rings[1]]]
    assert polygon_parts(rings[::-1]) == [[rings[1]], [rings[0]]]
    assert which == "multi_polygon"
    assert sum(part.area for part in area.geoms) == pytest.approx(sum(part.area for part in parts))


_OVERLAPPING_WITH_HOLES = {
    "a hole that reaches into the other part": (
        shapely.box(0, 0, 10, 10) - shapely.box(3, 2, 8, 8),
        shapely.box(5, 0, 15, 10.5),
    ),
    "two crossing holes": (
        shapely.Point(0, 0).buffer(10) - shapely.Point(0, 0).buffer(8),
        shapely.Point(6, 0).buffer(10) - shapely.Point(6, 0).buffer(8),
    ),
    "a hole in the shared area": (
        shapely.Point(0, 0).buffer(10) - shapely.Point(0, 0).buffer(2),
        shapely.Point(4, 0).buffer(10),
    ),
    "a hole in the hole of the other part": (
        shapely.Point(0, 0).buffer(10) - shapely.Point(0, 0).buffer(2),
        shapely.Point(3, 0).buffer(10) - shapely.Point(3, 0).buffer(8),
    ),
}


@pytest.mark.parametrize("parts", _OVERLAPPING_WITH_HOLES.values(), ids=_OVERLAPPING_WITH_HOLES)
@pytest.mark.parametrize("step", [1, -1])
def test_parts_that_overlap_keep_their_holes(parts: tuple[Any, Any], step: int) -> None:
    _, area = _sent_area(spatial_filter={"geometry": shapely.MultiPolygon(parts[::step])})

    assert [part.normalize() for part in area.geoms] == [part.normalize() for part in parts[::step]]


@pytest.mark.parametrize("over", [0.0000001, -0.0000001])
@pytest.mark.parametrize("hole_first", [True, False])
def test_a_hole_with_a_rounded_vertex_at_the_edge_stays_a_hole(over: float, *, hole_first: bool) -> None:
    north = [[5, 10 + over], [4, 3], [6, 3], [5, 10 + over]]
    west = [[-over, 5], [3, 6], [3, 4], [-over, 5]]
    for hole in (north, west):
        rings = [hole, _LEFT] if hole_first else [_LEFT, hole]

        assert polygon_parts(rings) == [[_LEFT, hole]]


@pytest.mark.parametrize("rings", list(itertools.permutations(range(3))))
def test_an_island_as_wide_as_its_hole_is_a_part_whatever_the_order(rings: tuple[int, ...]) -> None:
    hole, island = _square(2, 2, 6)[::-1], [[2, 5], [5, 8], [8, 5], [5, 2], [2, 5]]
    ordered = [(_LEFT, hole, island)[index] for index in rings]

    parts = polygon_parts(ordered)

    assert sorted(parts, key=len) == [[island], [_LEFT, hole]]


def test_two_equal_rings_do_not_cancel_each_other() -> None:
    assert _sent_area(spatial_filter={"geometry": {"rings": [_LEFT, _LEFT]}})[1].geoms[0].area == 100


@pytest.mark.parametrize(("west", "east", "box"), [(180, -170, (-180, -170)), (170, -180, (170, 180))])
def test_a_box_that_ends_at_the_antimeridian_has_one_side(west: int, east: int, box: tuple[int, int]) -> None:
    which, area = _sent_area(bbox=(west, -10, east, 10))

    assert which == "polygon"
    assert area.equals(shapely.box(box[0], -10, box[1], 10))


def test_a_geojson_multipolygon_filter_is_sent_as_several_polygons() -> None:
    expected = shapely.MultiPolygon([(_LEFT, [_HOLE_IN_LEFT]), (_RIGHT, [])])

    which, area = _sent_area(spatial_filter={"geometry": expected})

    assert which == "multi_polygon"
    assert area.equals(expected)


def test_an_island_in_a_lake_is_a_part_and_its_pond_a_hole_of_the_island() -> None:
    land, lake = _square(0, 0, 100), _square(10, 10, 80)[::-1]
    island, pond = _square(20, 20, 60), _square(30, 30, 10)[::-1]
    expected = shapely.MultiPolygon([(land, [lake]), (island, [pond])])

    assert shape(geometry_to_geo_interface({"rings": [land, lake, island, pond]})).equals(expected)


def test_a_hole_that_touches_its_exterior_stays_a_hole() -> None:
    triangle = [[0, 0], [4, 1], [4, 2], [0, 0]]
    exterior = _square(0, 0, 10)

    result = shape(geometry_to_geo_interface({"rings": [exterior, triangle]}))

    assert result.geom_type == "Polygon"
    assert len(result.interiors) == 1


def test_parts_that_a_service_wound_the_wrong_way_stay_separate_polygons() -> None:
    left, right = _LEFT[::-1], _RIGHT[::-1]

    result = shape(geometry_to_geo_interface({"rings": [left, right]}))

    assert result.area == 200


def test_a_multipolygon_that_grpc_returns_keeps_its_holes_whatever_its_winding() -> None:
    from honua_sdk.grpc._generated.geospatial.v1 import spatial_types_pb2 as spatial

    def sequence(ring: list[list[float]]) -> Any:
        return spatial.CoordinateSequence(coords=[spatial.Coordinate(x=x, y=y) for x, y in ring])

    counter_clockwise_exteriors = [[_LEFT[::-1], _HOLE_IN_LEFT[::-1]], [_RIGHT[::-1], _HOLE_IN_RIGHT[::-1]]]
    geometry = spatial.Geometry()
    for rings in counter_clockwise_exteriors:
        geometry.multi_polygon.polygons.add().rings.extend(sequence(ring) for ring in rings)

    result = shape(geometry_to_geo_interface(_convert_geometry(geometry)))

    assert result.equals(shapely.MultiPolygon([(_LEFT, [_HOLE_IN_LEFT]), (_RIGHT, [_HOLE_IN_RIGHT])]))
