"""Tests for expanded honua_sdk.geometry spatial operations and conversions."""

from __future__ import annotations

import math

import pytest

from honua_sdk.geometry import (
    area,
    buffer,
    centroid,
    contains,
    difference,
    distance,
    from_geojson,
    from_geoservices,
    intersection,
    intersects,
    is_valid,
    length,
    make_valid,
    simplify,
    symmetric_difference,
    to_geojson,
    to_geoservices,
    union,
    within,
)
from honua_sdk.models import Feature


def test_geometry_planar_operations_and_predicates() -> None:
    shapely_geom = pytest.importorskip("shapely.geometry")

    square_a = {"type": "Polygon", "coordinates": [[[0, 0], [4, 0], [4, 4], [0, 4], [0, 0]]]}
    square_b = {"rings": [[[2, 2], [6, 2], [6, 6], [2, 6], [2, 2]]]}
    inner_pt = Feature(attributes={"id": 1}, geometry={"x": 2.0, "y": 2.0})
    outer_pt = {"type": "Point", "coordinates": [10.0, 2.0]}

    assert area(square_a) == pytest.approx(16.0)
    assert length(square_a) == pytest.approx(16.0)
    c = centroid(square_a)
    assert (c.x, c.y) == pytest.approx((2.0, 2.0))

    inter = intersection(square_a, square_b)
    assert area(inter) == pytest.approx(4.0)

    merged = union(square_a, square_b)
    assert area(merged) == pytest.approx(28.0)
    merged_seq = union([square_a, square_b])
    assert area(merged_seq) == pytest.approx(28.0)

    diff = difference(square_a, square_b)
    assert area(diff) == pytest.approx(12.0)

    sym = symmetric_difference(square_a, square_b)
    assert area(sym) == pytest.approx(24.0)

    buffered = buffer({"x": 0.0, "y": 0.0}, 1.0, quad_segs=32)
    assert area(buffered) == pytest.approx(math.pi, rel=1e-2)

    assert contains(square_a, inner_pt) is True
    assert within(inner_pt, square_a) is True
    assert contains(square_a, outer_pt) is False
    assert intersects(square_a, square_b) is True
    assert intersects(square_a, outer_pt) is False
    assert distance(square_a, outer_pt) == pytest.approx(6.0)

    # Simplify jagged line
    line = shapely_geom.LineString([(0, 0), (1, 0.01), (2, -0.01), (3, 0)])
    simple = simplify(line, 0.1)
    assert len(simple.coords) == 2

    # Invalid bowtie polygon -> is_valid / make_valid
    bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [2, 2], [2, 0], [0, 2], [0, 0]]]}
    assert is_valid(bowtie) is False
    repaired = make_valid(bowtie)
    assert is_valid(repaired) is True
    assert area(repaired) == pytest.approx(2.0)


def test_geometry_geojson_and_geoservices_conversions() -> None:
    shapely_geom = pytest.importorskip("shapely.geometry")

    pt = shapely_geom.Point(-157.85, 21.31)
    assert to_geojson(pt) == {"type": "Point", "coordinates": [-157.85, 21.31]}
    assert to_geoservices(pt, wkid=4326) == {
        "x": -157.85,
        "y": 21.31,
        "spatialReference": {"wkid": 4326},
    }

    pt3d = shapely_geom.Point(1.0, 2.0, 3.0)
    assert to_geoservices(pt3d) == {"x": 1.0, "y": 2.0, "z": 3.0}

    mp = {"type": "MultiPoint", "coordinates": [[0, 0], [1, 1]]}
    assert to_geoservices(mp) == {"points": [[0, 0], [1, 1]]}

    ls = {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}
    assert to_geoservices(ls) == {"paths": [[[0, 0], [1, 1]]]}

    mls = {"type": "MultiLineString", "coordinates": [[[0, 0], [1, 1]], [[2, 2], [3, 3]]]}
    assert to_geoservices(mls) == {"paths": [[[0, 0], [1, 1]], [[2, 2], [3, 3]]]}

    poly = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    gs_poly = to_geoservices(poly, spatial_reference={"wkid": 3857})
    assert gs_poly == {
        "rings": [[[0, 0], [1, 0], [1, 1], [0, 0]]],
        "spatialReference": {"wkid": 3857},
    }
    assert from_geoservices(gs_poly).area == pytest.approx(0.5)
    assert from_geojson(poly).area == pytest.approx(0.5)

    mpoly = {
        "type": "MultiPolygon",
        "coordinates": [
            [[[0, 0], [1, 0], [1, 1], [0, 0]]],
            [[[2, 2], [3, 2], [3, 3], [2, 2]]],
        ],
    }
    assert len(to_geoservices(mpoly)["rings"]) == 2

    # Roundtrip GeoServices -> GeoJSON
    assert to_geojson({"x": 5, "y": 6}) == {"type": "Point", "coordinates": [5.0, 6.0]}


def test_geometry_validation_errors() -> None:
    pytest.importorskip("shapely.geometry")

    with pytest.raises(ValueError, match="distance"):
        buffer({"x": 0, "y": 0}, math.nan)
    with pytest.raises(ValueError, match="quad_segs"):
        buffer({"x": 0, "y": 0}, 1.0, quad_segs=0)
    with pytest.raises(ValueError, match="cap_style"):
        buffer({"x": 0, "y": 0}, 1.0, cap_style="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="join_style"):
        buffer({"x": 0, "y": 0}, 1.0, join_style="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="non-negative"):
        simplify({"x": 0, "y": 0}, -1.0)
    with pytest.raises(ValueError, match="wkid"):
        to_geoservices({"x": 0, "y": 0}, wkid=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="GeometryCollection"):
        to_geoservices({"type": "GeometryCollection", "geometries": []})
    with pytest.raises(TypeError, match="mapping"):
        from_geojson("not-a-mapping")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="mapping"):
        from_geoservices(123)  # type: ignore[arg-type]
