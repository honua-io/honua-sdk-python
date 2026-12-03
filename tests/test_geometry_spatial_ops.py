"""Tests for expanded honua_sdk.geometry spatial operations and conversions."""

from __future__ import annotations

import math

import pytest

from honua_sdk.geometry import (
    BufferOptions,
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
    assert (centroid(square_a).x, centroid(square_a).y) == pytest.approx((2.0, 2.0))
    assert area(intersection(square_a, square_b)) == pytest.approx(4.0)
    assert area(union(square_a, square_b)) == pytest.approx(28.0)
    assert area(union([square_a, square_b])) == pytest.approx(28.0)
    assert area(difference(square_a, square_b)) == pytest.approx(12.0)
    assert area(symmetric_difference(square_a, square_b)) == pytest.approx(24.0)
    assert area(buffer({"x": 0.0, "y": 0.0}, 1.0, BufferOptions(quad_segs=32))) == pytest.approx(math.pi, rel=1e-2)

    assert contains(square_a, inner_pt) is True
    assert within(inner_pt, square_a) is True
    assert contains(square_a, outer_pt) is False
    assert intersects(square_a, square_b) is True
    assert distance(square_a, outer_pt) == pytest.approx(6.0)

    line = shapely_geom.LineString([(0, 0), (1, 0.01), (2, -0.01), (3, 0)])
    assert len(simplify(line, 0.1, mode="fast").coords) == 2

    bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [2, 2], [2, 0], [0, 2], [0, 0]]]}
    assert is_valid(bowtie) is False
    repaired = make_valid(bowtie)
    assert is_valid(repaired) is True and area(repaired) == pytest.approx(2.0)


def test_geometry_geoservices_winding_and_3d_z_roundtrip() -> None:
    shapely_geom = pytest.importorskip("shapely.geometry")

    # Two disjoint counter-clockwise GeoJSON squares MUST orient clockwise in GeoServices
    # so they round-trip back to MultiPolygon (not a Polygon with an exterior hole!).
    ccw_multipoly = {
        "type": "MultiPolygon",
        "coordinates": [
            [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]],
            [[[5, 5], [6, 5], [6, 6], [5, 6], [5, 5]]],
        ],
    }
    gs_multi = to_geoservices(ccw_multipoly, wkid=4326)
    roundtripped = to_geojson(gs_multi)
    assert roundtripped["type"] == "MultiPolygon"
    assert area(roundtripped) == pytest.approx(2.0)

    # 3D LineString, MultiPoint, and Polygon preserve Z via hasZ: True
    line3d = {"type": "LineString", "coordinates": [[0.0, 0.0, 3.0], [1.0, 1.0, 4.0]]}
    gs_line3d = to_geoservices(line3d)
    assert gs_line3d["hasZ"] is True
    assert to_geojson(gs_line3d)["coordinates"] == [[0.0, 0.0, 3.0], [1.0, 1.0, 4.0]]

    mp3d = {"type": "MultiPoint", "coordinates": [[0.0, 0.0, 5.0], [2.0, 2.0, 6.0]]}
    assert to_geoservices(mp3d)["hasZ"] is True

    pt3d = shapely_geom.Point(1.0, 2.0, 3.0)
    assert to_geoservices(pt3d) == {"x": 1.0, "y": 2.0, "z": 3.0}
    poly = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    assert from_geoservices(to_geoservices(poly, spatial_reference={"wkid": 3857})).area == pytest.approx(0.5)
    assert from_geojson(poly).area == pytest.approx(0.5)


def test_geometry_validation_errors() -> None:
    pytest.importorskip("shapely.geometry")

    with pytest.raises(ValueError, match="distance"):
        buffer({"x": 0, "y": 0}, math.nan)
    with pytest.raises(ValueError, match="quad_segs"):
        BufferOptions(quad_segs=0)
    with pytest.raises(ValueError, match="cap_style"):
        BufferOptions(cap_style="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="join_style"):
        BufferOptions(join_style="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="non-negative"):
        simplify({"x": 0, "y": 0}, -1.0)
    with pytest.raises(ValueError, match="mode"):
        simplify({"x": 0, "y": 0}, 0.1, mode="bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="wkid"):
        to_geoservices({"x": 0, "y": 0}, wkid=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="GeometryCollection"):
        to_geoservices({"type": "GeometryCollection", "geometries": []})
    with pytest.raises(TypeError, match="mapping"):
        from_geojson("not-a-mapping")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="mapping"):
        from_geoservices(123)  # type: ignore[arg-type]
